"""Export and merge-import of the operator's data (`BACKUP-1`, `BACKUP-2`).

**Export** gathers every table that marked itself for backup (``services/backup/manifest``),
opens each sealed column with the login vault, and re-seals the whole payload under a
separate operator-supplied backup secret (``services/backup/envelope``). The result is one
file with no plainly-readable user data that opens with nothing but that secret on another host
with the memory for it: the login password is neither needed there nor sufficient here.

**Import** opens the file and merges it (``services/backup/merge``).

Private threads and uploads are in every backup of their groups and come back private, so
exporting those groups takes an open Private area: the file can be read anywhere with a
passphrase chosen on the spot. An import takes one too where a PIN is set (``routes/backup.py``),
since its report and what it links could say what the area holds. No count includes private rows.

The secrets manager (``models/secret``) carries no backup marker: its whole point is a second
lock, which a file protected by one operator-supplied secret would undo.
"""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import zlib
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import BinaryIO

from sqlalchemy import Engine
from sqlmodel import Session

from core.db import in_session
from core.exceptions import HephaestusError, PrivateAreaLocked
from core.serde import parse_json
from core.vault import Vault
from services.settings_store import SettingsStore
from services.shapes import as_dict, dict_list

from .codec import RowCodec
from .envelope import (
    MAX_PAYLOAD_BYTES,
    BackupTooLargeError,
    OpenedFile,
    SealedFile,
    open_file,
    seal,
)
from .manifest import discover_entities, sections
from .merge import FileTable, Merger
from .reader import RESTORED_KEY, OwnedRows, is_counted
from .report import BackupImportReport, BackupManifest, BackupManifestItem

# Where the last export's manifest is remembered, so the screen can say what the operator
# last took and when.
LAST_EXPORT_KEY = "backup.last_export"

# Uploads dominate a large backup and are mostly compressed already: a higher level spends
# minutes on them for a few percent.
_GZIP_LEVEL = 1
_UNPACK_CHUNK = 1024 * 1024


class BackupPayloadError(HephaestusError):
    """The file decrypted, but its contents are not a payload this build understands."""


class _Tally:
    """Counts and sizes, summed per section."""

    def __init__(self, names: Iterable[str]) -> None:
        self._counts: dict[str, int] = dict.fromkeys(names, 0)
        self._sizes: dict[str, int] = {}

    def add(self, section: str, count: int, size: int | None) -> None:
        self._counts[section] = self._counts.get(section, 0) + count
        if size is not None:
            self._sizes[section] = self._sizes.get(section, 0) + size

    def items(self) -> tuple[BackupManifestItem, ...]:
        return tuple(
            BackupManifestItem(name=name, count=count, size=self._sizes.get(name))
            for name, count in self._counts.items()
        )


class BackupService:
    def __init__(self, engine: Engine, vault: Vault, settings: SettingsStore) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault
        self._settings: SettingsStore = settings
        # Markers no import order satisfies fail the boot, not a restore months later.
        _ = sections()

    # --- what's in the box ----------------------------------------------------------

    def sections(self) -> tuple[str, ...]:
        """The groups an export can actually produce, discovered from the models."""
        return sections()

    async def counts(self, owner_id: str) -> tuple[BackupManifestItem, ...]:
        """How much each group would export right now, private rows aside. Counted in SQL,
        so nothing is decrypted to draw the page."""

        def work(session: Session) -> tuple[BackupManifestItem, ...]:
            owned, tally = OwnedRows(session, owner_id), _Tally(())
            for entity in discover_entities():
                tally.add(entity.spec.section, owned.count(entity), owned.size(entity))
            return tally.items()

        return await in_session(self._engine, work)

    async def last_manifest(self, owner_id: str) -> BackupManifest | None:
        """The manifest of the last export, or None if the operator has never taken one."""
        raw = await self._settings.get(owner_id, LAST_EXPORT_KEY)
        return BackupManifest.from_json(raw) if raw else None

    # --- export (`BACKUP-1`) --------------------------------------------------------

    async def export(
        self,
        owner_id: str,
        secret: str,
        *,
        include: Sequence[str] | None = None,
        private_open: bool = False,
    ) -> tuple[SealedFile, BackupManifest]:
        """Build the encrypted file plus the manifest describing what went into it. The
        caller reports it delivered with :meth:`record_export`.

        ``include`` names the groups to take (None ⇒ everything). A named group with no
        marked entity behind it contributes nothing and is reported as empty rather than
        invented.

        ``private_open`` says the caller may see the Private area now. It is settled once, up
        front: a group is exported with every private row it has or not at all, so the area
        relocking midway changes nothing.

        Raises:
            BackupTooLargeError: there is more than one file can hold.
            PrivateAreaLocked: a wanted group can hold private rows, this host can too, and
                ``private_open`` is false.
        """
        if not secret:
            raise ValueError("a backup secret is required")
        wanted = None if include is None else frozenset(include)
        created_at = datetime.now(UTC)
        guarded = not private_open and any(
            entity.spec.private_flag is not None
            and (wanted is None or entity.spec.section in wanted)
            for entity in discover_entities()
        )

        def work(session: Session) -> tuple[bytes, int, tuple[BackupManifestItem, ...]]:
            owned = OwnedRows(session, owner_id)
            # In the snapshot the rows are read from, so none can turn private in between.
            if guarded and owned.may_hold_private():
                raise PrivateAreaLocked
            return self._payload(owned, created_at, wanted)

        raw, unpacked, items = await in_session(self._engine, work)
        # Argon2id is deliberately expensive; keep it off the event loop.
        file = await asyncio.to_thread(seal, secret, raw, created_at=created_at, unpacked=unpacked)
        return file, BackupManifest(created_at=created_at, items=items)

    async def record_export(self, owner_id: str, manifest: BackupManifest) -> None:
        """Remember an export as the last one."""
        await self._settings.set(owner_id, LAST_EXPORT_KEY, manifest.to_json())

    def _payload(
        self, owned: OwnedRows, created_at: datetime, wanted: frozenset[str] | None
    ) -> tuple[bytes, int, tuple[BackupManifestItem, ...]]:
        """The export document, gzipped, its size before that, and what it holds.

        Written as a stream, one row at a time, so what is in memory is the compressed
        result and a batch of rows rather than several copies of the operator's data.
        ``discover_entities`` keeps a section's entities together, so each section's object
        opens and closes in one pass.
        """
        tally = _Tally(sorted(wanted or ()))
        buffer = io.BytesIO()
        # mtime=0: the document stamps its own `created_at`.
        with gzip.GzipFile(fileobj=buffer, mode="wb", compresslevel=_GZIP_LEVEL, mtime=0) as gz:

            def write(text: str) -> None:
                _ = gz.write(text.encode())

            write('{"created_at": ' + json.dumps(created_at.isoformat()) + ', "sections": {')
            open_section: str | None = None
            for entity in discover_entities():
                spec = entity.spec
                if wanted is not None and spec.section not in wanted:
                    continue
                if spec.section != open_section:
                    write("}, " if open_section is not None else "")
                    write(json.dumps(spec.section) + ": {")
                else:
                    write(", ")
                open_section = spec.section
                write(json.dumps(entity.name) + ": [")
                codec = RowCodec(entity, self._vault)
                count = size = 0
                for index, stored in enumerate(owned.stream(entity, codec.columns)):
                    row = codec.encode(stored)
                    write((", " if index else "") + json.dumps(row))
                    if buffer.tell() > MAX_PAYLOAD_BYTES:
                        raise BackupTooLargeError(
                            "There is more here than one backup file can hold. "
                            + "Leave out Uploads and try again."
                        )
                    if is_counted(entity, row):
                        count += 1
                        bytes_held = row.get(spec.size_column) if spec.size_column else None
                        size += bytes_held if isinstance(bytes_held, int) else 0
                write("]")
                tally.add(spec.section, count, size if spec.size_column else None)
            write("}}}" if open_section is not None else "}}")
            unpacked = gz.tell()
        return buffer.getvalue(), unpacked, tally.items()

    # --- import (`BACKUP-2`) --------------------------------------------------------

    async def import_backup(
        self,
        owner_id: str,
        secret: str,
        source: BinaryIO,
        *,
        include: Sequence[str] | None = None,
        report: BackupImportReport | None = None,
    ) -> BackupImportReport:
        """Merge a backup file into this host's data. Idempotent: the same file imported
        twice writes nothing the second time. Nothing is written unless the whole file
        opens.

        ``report`` is filled in as the merge goes and returned at the end. A caller that
        passes its own can still read what was written after a failure.

        Raises:
            BackupSecretError: the secret is wrong, or the file was altered.
            BackupFormatError: the file is not a backup this build can open.
            BackupPayloadError: the file opened but holds something else.
            BackupTooLargeError: the file is bigger than this host opens.
        """
        file_sections = await asyncio.to_thread(_sections_of, secret, source)
        # Before the first row, whatever the file holds: see `OwnedRows.may_hold_private`.
        await self._settings.set(owner_id, RESTORED_KEY, "true")
        report = report or BackupImportReport()
        merger = Merger(self._engine, self._vault, owner_id, report)
        entities = discover_entities()
        tables = {
            entity.name: FileTable(
                entity, dict_list(file_sections.get(entity.spec.section, {}).get(entity.name))
            )
            for entity in entities
        }
        # The entities in import order, not the file's key order, so a row is written, or its
        # twin found, before the rows that point at it.
        for entity in entities:
            ref = entity.spec.part_of
            if ref is not None or (include is not None and entity.spec.section not in include):
                continue
            report.open(entity.spec.section)
            parts = [
                tables[part.name]
                for part in entities
                if part.spec.part_of is not None and part.spec.part_of.entity == entity.name
            ]
            for table in (tables[entity.name], *parts):
                if unread := _unread_columns(table):
                    report.unread.setdefault(entity.spec.section, []).extend(unread)
            if tables[entity.name].rows:
                await merger.merge(tables[entity.name], parts)

        in_file = {name for group in file_sections.values() for name in group}
        report.unknown = tuple(sorted(in_file - tables.keys()))
        return report


def _sections_of(secret: str, source: BinaryIO) -> dict[str, dict[str, object]]:
    """The file's rows, by section and then by entity name."""
    document = _decompressed(open_file(secret, source))
    try:
        payload = as_dict(parse_json(document))
        found = as_dict(payload["sections"]) if payload is not None else None
        if found is None:
            raise TypeError("a backup holds a mapping of sections")
    except (ValueError, KeyError, TypeError) as exc:
        raise BackupPayloadError("the backup's contents could not be read") from exc
    return {name: as_dict(group) or {} for name, group in found.items()}


def _decompressed(file: OpenedFile) -> bytes:
    """The payload unpacked, giving up as soon as it passes its limit."""
    limit = file.limit()
    document = io.BytesIO()
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(file.payload)) as packed:
            while chunk := packed.read(_UNPACK_CHUNK):
                if document.tell() + len(chunk) > limit:
                    raise BackupTooLargeError(
                        "That backup unpacks to far more than its size allows for."
                    )
                _ = document.write(chunk)
    except (OSError, EOFError, zlib.error) as exc:
        raise BackupPayloadError("the backup's contents could not be read") from exc
    return document.getvalue()


def _unread_columns(table: FileTable) -> list[str]:
    """The columns a file's rows carry that this build doesn't have."""
    carried = {name for row in table.rows for name in row}
    missing = carried - set(table.entity.model.__table__.c.keys())
    return [f"{table.entity.name}.{name}" for name in sorted(missing)]
