"""What IMAP puts on the wire: mailbox names going out, and responses coming back.

aioimaplib hands a response over as a flat list: text lines as ``bytes``, literals as
``bytearray``.
"""

from __future__ import annotations

import base64
import re

from .models import (
    ROLE_ARCHIVE,
    ROLE_DRAFTS,
    ROLE_INBOX,
    ROLE_OTHER,
    ROLE_SENT,
    ROLE_SPAM,
    ROLE_TRASH,
    MailFolder,
)

# IMAP special-use flags (RFC 6154) → our normalized roles. A server without special-use
# falls back to the well-known-name map below.
_SPECIAL_USE = {
    "\\inbox": ROLE_INBOX,
    "\\sent": ROLE_SENT,
    "\\drafts": ROLE_DRAFTS,
    "\\trash": ROLE_TRASH,
    "\\archive": ROLE_ARCHIVE,
    "\\junk": ROLE_SPAM,
    "\\all": ROLE_ARCHIVE,
}
_NAME_ROLES = {
    "inbox": ROLE_INBOX,
    "sent": ROLE_SENT,
    "sent items": ROLE_SENT,
    "sent mail": ROLE_SENT,
    "drafts": ROLE_DRAFTS,
    "trash": ROLE_TRASH,
    "deleted items": ROLE_TRASH,
    "archive": ROLE_ARCHIVE,
    "junk": ROLE_SPAM,
    "spam": ROLE_SPAM,
    "junk e-mail": ROLE_SPAM,
}

# `LIST` replies look like: (\HasNoChildren \Sent) "/" "[Gmail]/Sent Mail"
_LIST_LINE = re.compile(r'^\((?P<flags>[^)]*)\)\s+("?(?P<sep>[^"]*)"?|NIL)\s+(?P<name>.+)$')
_ESCAPED = re.compile(r"\\(.)")
_SHIFTED = re.compile(r"&([^-]*)-")
_UNPRINTABLE = re.compile(r"[^\x20-\x7e]+")
# aioimaplib finds the end of a reply by counting brackets, so after a label like `Todo :)` it
# leaves the `* ` on the replies that follow.
_FETCHED = re.compile(r"^(?:\* )?\d+ FETCH \(")
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
_UID = re.compile(r"\bUID (\d+)")
_FLAGS = re.compile(r"\bFLAGS \(([^)]*)\)")


def text_of(line: object) -> str:
    return line.decode("utf-8", "replace") if isinstance(line, bytes | bytearray) else str(line)


# --- names -----------------------------------------------------------------------


def quote(name: str) -> str:
    """A name as a quoted string, which one holding a space or a bracket has to be."""
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def unquote(token: str) -> str:
    quoted = len(token) > 1 and token.startswith('"') and token.endswith('"')
    return _ESCAPED.sub(r"\1", token[1:-1]) if quoted else token


def decode_name(name: str) -> str:
    """A mailbox name out of IMAP's modified UTF-7 (RFC 3501 §5.1.3). One that isn't valid
    is returned as it came."""

    def shifted(match: re.Match[str]) -> str:
        encoded = match.group(1)
        if not encoded:
            return "&"
        padded = encoded.replace(",", "/") + "=" * (-len(encoded) % 4)
        return base64.b64decode(padded, validate=True).decode("utf-16-be")

    try:
        return _SHIFTED.sub(shifted, name)
    except ValueError:
        return name


def encode_name(name: str) -> str:
    """The other way around."""

    def shifted(match: re.Match[str]) -> str:
        encoded = base64.b64encode(match.group().encode("utf-16-be")).decode()
        return f"&{encoded.rstrip('=').replace('/', ',')}-"

    return _UNPRINTABLE.sub(shifted, name.replace("&", "&-"))


# --- responses -------------------------------------------------------------------


def parse_list_line(line: object, *, by_name: bool = True) -> MailFolder | None:
    """One ``LIST`` reply. ``by_name`` also reads a role into a well-known name, for servers
    that don't flag theirs."""
    match = _LIST_LINE.match(text_of(line).strip())
    if match is None:
        return None
    flags = {flag.lower() for flag in match.group("flags").split()}
    if "\\noselect" in flags:
        return None
    path = unquote(match.group("name").strip())
    separator = match.group("sep") or "/"
    display = decode_name(path.split(separator)[-1])
    role = next((_SPECIAL_USE[flag] for flag in flags if flag in _SPECIAL_USE), None)
    if role is None and (by_name or path.upper() == "INBOX"):
        role = _NAME_ROLES.get(display.lower())
    return MailFolder(id=path, name=display, role=role or ROLE_OTHER)


def flags_of(text: str) -> set[str]:
    match = _FLAGS.search(text)
    return {flag.lower() for flag in match.group(1).split()} if match else set()


def fetched(lines: list[object]) -> dict[str, tuple[str, set[str]]]:
    """A FETCH of several messages that asked for no content, as uid → its text and flags."""
    entries: list[list[str]] = []
    for line in lines:
        text = text_of(line)
        if _FETCHED.match(text):
            entries.append([text])
        elif entries:
            entries[-1].append(text)
    found: dict[str, tuple[str, set[str]]] = {}
    for entry in entries:
        text = "\n".join(entry)
        # A label can be named anything, "UID 7" included.
        plain = _QUOTED.sub('""', text)
        uid = _UID.search(plain)
        if uid is not None:
            found[uid.group(1)] = (text, flags_of(plain))
    return found


def first_literal(lines: list[object]) -> bytes | None:
    """The first literal in a FETCH response — the raw RFC 5322 message.

    The message is the longest literal; picking by length rather than position is what keeps
    this robust across the server-to-server variation in how many chunks a FETCH is split into.
    """
    chunks = [line for line in lines if isinstance(line, bytes | bytearray) and len(line) > 32]
    # A line of many labels can be longer than a short message.
    literals = [chunk for chunk in chunks if isinstance(chunk, bytearray)] or chunks
    return bytes(max(literals, key=len)) if literals else None


def search_uids(lines: list[object]) -> list[str]:
    for line in lines:
        tokens = text_of(line).split()
        if tokens and all(token.isdigit() for token in tokens):
            return tokens
    return []
