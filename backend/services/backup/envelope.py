"""The backup file format: one file, encrypted under a **separate** backup secret.

`BACKUP-1` asks for a single file that carries no plainly-readable user data and that can be
decrypted on another host. The login-derived DEK cannot do that job: it never leaves this
machine and it is not something the operator can carry. So an export is sealed under a key
derived from a **recovery secret the operator supplies**, a passphrase or recovery key, and
that is the only thing needed to open it anywhere.

The file is JSON so it survives being mailed, copied, and stored anywhere text goes:

.. code-block:: json

    {"format": "hephaestus-backup", "version": 1, "created_at": "…",
     "kdf": {"algorithm": "argon2id-kek-v2", "salt": "…", "params": {"t": 4, "m": …, "p": 4}},
     "cipher": "AES-256-GCM", "unpacked": 123456, "payload": "<base64 nonce||ciphertext>"}

Everything outside ``payload`` is format bookkeeping and no part of it is user data. The
header is bound into the ciphertext as AEAD associated data, so editing it (pointing the salt
somewhere else, say) fails the open rather than silently decrypting something else.

``argon2id-kek-v1`` files carry no ``params``; they used ``crypto.KDF_V1`` and still open.
Neither do older files state what the payload unpacks to (``unpacked``, in bytes).

The payload can be gigabytes, so a file is written and read around it in chunks and never
parsed as one JSON document.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import BinaryIO

from pydantic import JsonValue

from core import crypto
from core.exceptions import HephaestusError
from core.serde import parse_json
from services.shapes import as_dict, as_int

FORMAT = "hephaestus-backup"
VERSION = 1
KDF_ALGORITHM = "argon2id-kek-v2"
_KDF_ALGORITHM_V1 = "argon2id-kek-v1"
CIPHER = "AES-256-GCM"

#: The cipher seals at most 2^31 - 1 bytes in one call; the slack is its nonce and tag.
MAX_PAYLOAD_BYTES = 2**31 - 1024
#: What surrounds the payload in a file: a few hundred bytes of header.
_MARGIN = 64 * 1024
#: Opening a file takes about seven times its size in memory, and reading what it unpacks to
#: about three times that, so a host opens a file only up to these shares of its memory.
_FILE_SHARE = 8
_DOCUMENT_SHARE = 4
_MEMORY_BYTES = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
MAX_FILE_BYTES = min(
    (MAX_PAYLOAD_BYTES + 1024) * 4 // 3 + _MARGIN,
    _MEMORY_BYTES // _FILE_SHARE,
)
MAX_DOCUMENT_BYTES = _MEMORY_BYTES // _DOCUMENT_SHARE
TOO_LARGE = f"That file is too large to open here (at most {MAX_FILE_BYTES / 1024**3:.1f} GB)."

#: For a file that doesn't state what it unpacks to. Real rows compress ten times or so, so
#: past the floor one that unpacks to far more is refused.
_MAX_RATIO = 100
_RATIO_FLOOR_BYTES = 256 * 1024 * 1024

#: Argon2 refuses a shorter one.
_MIN_SALT_BYTES = 8

#: A multiple of 3, so each chunk's base64 needs no padding.
_WRITE_CHUNK = 3 * 256 * 1024
_READ_CHUNK = 1024 * 1024
_PAYLOAD_FIELD = re.compile(rb'"payload"\s*:\s*"')


class BackupFormatError(HephaestusError):
    """The file is not a Hephaestus backup, or is a version this build can't read."""


class BackupSecretError(HephaestusError):
    """The backup secret is wrong, or the file has been altered since it was written."""


class BackupTooLargeError(HephaestusError):
    """More than one backup file can hold, or than this host can open."""


@dataclass(frozen=True)
class SealedFile:
    """A finished backup file, whose base64 is only spelled out as it is sent."""

    head: bytes
    sealed: bytes
    tail: bytes
    #: The bytes its payload unpacks to.
    unpacked: int = 0

    @property
    def size(self) -> int:
        return len(self.head) + (len(self.sealed) + 2) // 3 * 4 + len(self.tail)

    @property
    def opens_here(self) -> bool:
        """Whether this host would take the file back."""
        return self.size <= MAX_FILE_BYTES and self.unpacked <= MAX_DOCUMENT_BYTES

    @property
    def memory_needed(self) -> int:
        """The memory a host needs to open the file, in bytes."""
        return max(self.size * _FILE_SHARE, self.unpacked * _DOCUMENT_SHARE)

    def chunks(self) -> Iterator[bytes]:
        """The file's bytes, in order."""
        yield self.head
        view = memoryview(self.sealed)
        for start in range(0, len(view), _WRITE_CHUNK):
            yield base64.b64encode(view[start : start + _WRITE_CHUNK])
        yield self.tail


@dataclass(frozen=True)
class OpenedFile:
    """A file's payload, still packed."""

    payload: bytes
    #: The bytes it unpacks to, as its writer stated them. None in a file that doesn't say.
    unpacked: int | None

    def limit(self) -> int:
        """The most the payload may unpack to here.

        Raises ``BackupTooLargeError`` when this host lacks the memory for what it states.
        """
        if self.unpacked is None:
            guess = max(_RATIO_FLOOR_BYTES, len(self.payload) * _MAX_RATIO)
            return min(MAX_DOCUMENT_BYTES, guess)
        if self.unpacked > MAX_DOCUMENT_BYTES:
            memory = math.ceil(self.unpacked * _DOCUMENT_SHARE / 1024**3)
            raise BackupTooLargeError(
                f"That backup is too large to unpack here. It takes a host with {memory} GB "
                + "of memory."
            )
        return self.unpacked


def _aad(header: Mapping[str, object]) -> bytes:
    return json.dumps(header, sort_keys=True, separators=(",", ":")).encode()


def seal(
    secret: str, payload: bytes, *, created_at: datetime | None = None, unpacked: int = 0
) -> SealedFile:
    """Wrap ``payload``, which unpacks to ``unpacked`` bytes, into a self-describing, encrypted
    file. CPU-heavy (Argon2id): call it off the event loop."""
    if not secret:
        raise ValueError("a backup secret is required")
    salt = crypto.generate_salt()
    params = crypto.current_kdf()
    key = crypto.derive_kek(secret, salt, params)
    kdf: dict[str, JsonValue] = {
        "algorithm": KDF_ALGORITHM,
        "salt": base64.b64encode(salt).decode(),
        "params": {**params.to_json()},
    }
    header: dict[str, JsonValue] = {
        "format": FORMAT,
        "version": VERSION,
        "created_at": (created_at or datetime.now(UTC)).isoformat(),
        "kdf": kdf,
        "cipher": CIPHER,
    }
    if unpacked:
        header["unpacked"] = unpacked
    return SealedFile(
        head=json.dumps(header).removesuffix("}").encode() + b', "payload": "',
        sealed=crypto.aead_encrypt(key, payload, _aad(header)),
        tail=b'"}',
        unpacked=unpacked,
    )


def open_file(secret: str, source: BinaryIO) -> OpenedFile:
    """Recover a file's payload.

    Raises:
        BackupTooLargeError: the file is bigger than this host opens.
        BackupFormatError: it isn't one of our files, or not one this build can open.
        BackupSecretError: the secret is wrong or the file was altered. Told apart from the
            others, since only this one is the operator's to fix by retyping.
    """
    if not secret:
        raise ValueError("a backup secret is required")
    header, sealed = _split(source)
    if header.get("format") != FORMAT:
        raise BackupFormatError("That file is not a Hephaestus backup.")
    if header.get("version") != VERSION:
        raise BackupFormatError(f"Backup format version {header.get('version')!r} isn't supported.")
    salt, params = _kdf(header)
    key = crypto.derive_kek(secret, salt, params)
    try:
        payload = crypto.aead_decrypt(key, sealed, _aad(header))
    except Exception as exc:  # AEAD failure is one answer: it didn't open
        raise BackupSecretError(
            "The recovery passphrase is wrong, or the file was altered."
        ) from exc
    return OpenedFile(payload, as_int(header.get("unpacked")))


def _kdf(header: Mapping[str, object]) -> tuple[bytes, crypto.KdfParams]:
    kdf = as_dict(header.get("kdf")) or {}
    try:
        match kdf.get("algorithm"):
            case algorithm if algorithm == _KDF_ALGORITHM_V1:
                params = crypto.KDF_V1
            case algorithm if algorithm == KDF_ALGORITHM:
                params = crypto.KdfParams.from_json(kdf.get("params"))
            case _:
                raise BackupFormatError("This backup's key derivation isn't supported.")
        if not _reasonable(params):
            raise ValueError("the key derivation cost is out of range")
        salt_text = kdf["salt"]
        if not isinstance(salt_text, str):
            raise TypeError("a salt is base64 text")
        salt = base64.b64decode(salt_text)
        if len(salt) < _MIN_SALT_BYTES:
            raise ValueError("the salt is too short")
        return salt, params
    except (KeyError, TypeError, ValueError) as exc:
        raise BackupFormatError("The backup file is damaged.") from exc


def _reasonable(params: crypto.KdfParams) -> bool:
    """Whether a file's stated cost is one Argon2 accepts and this process can afford. The
    file is not authenticated yet, so it could ask for any amount of memory (KiB)."""
    return (
        1 <= params.time_cost <= 16
        and 1 <= params.parallelism <= 16
        and 8 * params.parallelism <= params.memory_cost <= 2 * 1024 * 1024
    )


def _split(source: BinaryIO) -> tuple[dict[str, object], bytes]:
    """The file's header and its sealed payload, the payload decoded as it is read."""
    if source.seek(0, os.SEEK_END) > MAX_FILE_BYTES:
        raise BackupTooLargeError(TOO_LARGE)
    _ = source.seek(0)
    head = source.read(_MARGIN)
    field = _PAYLOAD_FIELD.search(head)
    if field is None:
        raise BackupFormatError("That file is not a Hephaestus backup.")
    _ = source.seek(field.end())
    try:
        sealed = b"".join(_payload_bytes(source))
        header = as_dict(parse_json(head[: field.end()] + b'"' + source.read(_MARGIN)))
        if header is None:
            raise TypeError("a backup file is one JSON object")
    except (TypeError, ValueError) as exc:
        raise BackupFormatError("The backup file is damaged or incomplete.") from exc
    _ = header.pop("payload", None)
    return header, sealed


def _payload_bytes(source: BinaryIO) -> Iterator[bytes]:
    """Base64 text decoded up to its closing quote, leaving ``source`` just past it.

    Raises ``ValueError`` for text that isn't base64 or never closes.
    """
    pending = b""
    while chunk := source.read(_READ_CHUNK):
        end = chunk.find(b'"')
        if end >= 0:
            _ = source.seek(end + 1 - len(chunk), os.SEEK_CUR)
            yield base64.b64decode(pending + chunk[:end], validate=True)
            return
        text = pending + chunk
        whole = len(text) - len(text) % 4
        yield base64.b64decode(text[:whole], validate=True)
        pending = text[whole:]
    raise ValueError("the payload never closes")
