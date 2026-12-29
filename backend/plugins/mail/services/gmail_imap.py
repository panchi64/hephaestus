"""The operator's Gmail labels over IMAP, for an account connected with an app password.

Gmail serves each label as a mailbox, so the mailbox commands create, rename and delete them,
and reports the ones on a message as ``X-GM-LABELS``. A label's id is its name as IMAP writes
it.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import override

import aioimaplib

from .errors import MailError, MailUnsupportedError
from .imap_wire import decode_name, encode_name, parse_list_line, quote, text_of, unquote
from .models import ROLE_OTHER, MailFolder, MailLabel, by_name
from .transport import LabelStore

#: Advertised by servers that answer ``X-GM-LABELS``.
GMAIL_CAPABILITY = "X-GM-EXT-1"
LABELS_ITEM = "X-GM-LABELS"
#: Gmail's own id for an email, the same under every label.
EMAIL_ID_ITEM = "X-GM-MSGID"

type Session = Callable[[], AbstractAsyncContextManager[aioimaplib.IMAP4_SSL]]
type Select = Callable[[aioimaplib.IMAP4_SSL, str], Awaitable[None]]
type Run = Callable[[Awaitable[aioimaplib.Response]], Awaitable[tuple[str, list[object]]]]

_ITEM = re.compile(rf"{LABELS_ITEM} \(")
_EMAIL_ID = re.compile(rf"{EMAIL_ID_ITEM} (\d+)")
_TOKEN = re.compile(r'\s*("(?:[^"\\]|\\.)*"|[^\s()"]+)')
_LITERAL = re.compile(r"\{\d+\}$")
_SYSTEM = ("[gmail]", "[googlemail]")


def is_label(folder: MailFolder) -> bool:
    return folder.role == ROLE_OTHER and _is_own(folder.id)


def _is_own(path: str) -> bool:
    return path.upper() != "INBOX" and not path.lower().startswith(_SYSTEM)


def _label(path: str) -> MailLabel:
    return MailLabel(id=path, name=decode_name(path))


def without(lines: list[object], message: bytes) -> str:
    """A FETCH response's text without the email in it, whose sender could have written
    something that reads as a label list."""
    return "\n".join(text_of(line) for line in lines if line != message)


def email_id_in(text: str) -> str | None:
    found = _EMAIL_ID.search(text)
    return found.group(1) if found else None


def labels_in(text: str, folder: str) -> tuple[MailLabel, ...]:
    """The operator's labels in a FETCH response's text, with the open folder's own, which
    Gmail leaves out."""
    found = {folder} if _is_own(folder) else set[str]()
    start = _ITEM.search(text)
    position = start.end() if start is not None else len(text)
    while token := _TOKEN.match(text, position):
        position = token.end()
        name = unquote(token.group(1))
        if _LITERAL.match(token.group(1)):
            # The name itself is the next line.
            name, _, _ = text[position + 1 :].partition("\n")
            position += 1 + len(name)
        # Gmail's own labels start with a backslash, as in `\Inbox`.
        if name and not name.startswith("\\"):
            found.add(name)
    return by_name(_label(path) for path in found)


class GmailImapLabels(LabelStore):
    """``session``, ``select`` and ``run`` are the transport's own, so its lock and its
    reconnecting hold here too."""

    def __init__(self, session: Session, select: Select, run: Run) -> None:
        self._session: Session = session
        self._select: Select = select
        self._run: Run = run

    @override
    async def all(self) -> list[MailLabel]:
        async with self._session() as client:
            return await self._listed(client)

    @override
    async def create(self, name: str) -> MailLabel:
        path = encode_name(name)
        async with self._session() as client:
            await self._require(client.create(quote(path)), "create the label")
        return _label(path)

    @override
    async def rename(self, label: MailLabel, name: str) -> dict[str, MailLabel]:
        path = encode_name(name)
        async with self._session() as client:
            # A rename takes the mailboxes nested under it along (RFC 3501 §6.3.5).
            listed = await self._listed(client)
            await self._leave(client)
            await self._require(client.rename(quote(label.id), quote(path)), "rename the label")
        return {
            old.id: _label(path + old.id[len(label.id) :])
            for old in listed
            if old.id == label.id or old.id.startswith(f"{label.id}/")
        }

    @override
    async def delete(self, label: MailLabel) -> None:
        async with self._session() as client:
            await self._leave(client)
            await self._require(client.delete(quote(label.id)), "delete the label")

    @override
    async def apply(
        self, folder: str, uid: str, *, add: Sequence[MailLabel], remove: Sequence[MailLabel]
    ) -> None:
        async with self._session() as client:
            await self._select(client, folder)
            for verb, labels in ((f"+{LABELS_ITEM}", add), (f"-{LABELS_ITEM}", remove)):
                if labels:
                    names = " ".join(quote(label.id) for label in labels)
                    stored = client.uid("store", uid, verb, f"({names})")
                    await self._require(stored, "change this email's labels")

    async def _listed(self, client: aioimaplib.IMAP4_SSL) -> list[MailLabel]:
        if not client.has_capability(GMAIL_CAPABILITY):
            raise MailUnsupportedError("this mail server has no labels")
        status, lines = await self._run(client.list('""', "*"))
        if status != "OK":
            raise MailError("the server refused to list this account's labels")
        folders = [parse_list_line(line, by_name=False) for line in lines]
        return list(by_name(_label(f.id) for f in folders if f is not None and is_label(f)))

    async def _leave(self, client: aioimaplib.IMAP4_SSL) -> None:
        """Close whatever label is open, since a server may refuse to change that one."""
        await self._select(client, "INBOX")

    async def _require(self, command: Awaitable[aioimaplib.Response], what: str) -> None:
        status, _lines = await self._run(command)
        if status != "OK":
            raise MailError(f"the mail server refused to {what}")
