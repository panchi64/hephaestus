"""A mailbox read from a file, with no server behind it.

For the dev instance only: the eval suite's mail scenarios need a mailbox whose contents
are known and whose sends go nowhere. ``MailService`` offers the provider only when
``HEPHAESTUS_MAIL_FIXTURE`` is set, so the operator's instance can never be given an
account of this kind.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import ClassVar, override

from pydantic import BaseModel, ConfigDict, Field

from .errors import MailError, MailUnavailableError, MailUnsupportedError
from .models import (
    ROLE_INBOX,
    ROLE_SENT,
    AccountSpec,
    MailAddress,
    MailBody,
    MailFolder,
    MailHeader,
    MailLabel,
    MessageState,
    OutgoingMail,
    TransportCapabilities,
    by_name,
)
from .transport import LabelStore

PROVIDER_FIXTURE = "fixture"
#: The account ``config`` key holding the mailbox file's path.
MAILBOX_KEY = "mailbox"
_INBOX = "INBOX"
_SENT = "Sent"
_SNIPPET_CHARS = 140


class FixtureMessage(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    uid: str
    sender: str
    sender_name: str | None = None
    subject: str
    text: str
    received_at: datetime
    seen: bool = False
    labels: tuple[str, ...] = ()


class Mailbox(BaseModel):
    """The file's shape: the inbox, oldest first."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    messages: list[FixtureMessage] = Field(default_factory=list)


class FixtureLabels(LabelStore):
    """Labels known by name, as in Outlook. A change to a message's labels outranks the file
    until the file is written again."""

    def __init__(self, messages: Callable[[], list[FixtureMessage]]) -> None:
        self._messages: Callable[[], list[FixtureMessage]] = messages
        self._created: set[str] = set()
        self._changed: dict[str, set[str]] = {}

    def forget_changes(self) -> None:
        self._created.clear()
        self._changed.clear()

    def on(self, message: FixtureMessage) -> tuple[MailLabel, ...]:
        names = self._changed.get(message.uid, message.labels)
        return by_name(MailLabel(id=name, name=name) for name in names)

    @override
    async def all(self) -> list[MailLabel]:
        used = {label for message in self._messages() for label in self.on(message)}
        return list(by_name(used | {MailLabel(id=name, name=name) for name in self._created}))

    @override
    async def create(self, name: str) -> MailLabel:
        self._created.add(name)
        return MailLabel(id=name, name=name)

    @override
    async def rename(self, label: MailLabel, name: str) -> dict[str, MailLabel]:
        renamed = {
            old.id: name + old.name[len(label.name) :]
            for old in await self.all()
            if old.id == label.id or old.name.startswith(f"{label.name}/")
        }
        self._replace(renamed)
        return {old: MailLabel(id=new, name=new) for old, new in renamed.items()}

    @override
    async def delete(self, label: MailLabel) -> None:
        self._replace({label.id: None})

    @override
    async def apply(
        self, folder: str, uid: str, *, add: Sequence[MailLabel], remove: Sequence[MailLabel]
    ) -> None:
        message = next((m for m in self._messages() if m.uid == uid), None)
        if message is None:
            raise MailError("that message is no longer on the server")
        carried = {label.id for label in self.on(message)}
        self._changed[uid] = (carried | {label.id for label in add}) - {
            label.id for label in remove
        }

    def _replace(self, names: Mapping[str, str | None]) -> None:
        def followed(labels: Iterable[str]) -> set[str]:
            return {new for old in labels if (new := names.get(old, old)) is not None}

        for message in self._messages():
            carried = {label.id for label in self.on(message)}
            if carried & names.keys():
                self._changed[message.uid] = followed(carried)
        # A label is kept even once no message has it.
        self._created = followed(self._created | {old for old in names if names[old]})


class FixtureTransport:
    """Implements :class:`~plugins.mail.services.transport.MailTransport` over one file.

    The file is read on every call, so a reseed shows up without a restart. Sends, flags,
    labels and deletes are kept in memory, reach nothing, and are gone on restart or once the
    file is written again."""

    def __init__(self, spec: AccountSpec) -> None:
        self._path: Path = Path(str(spec.config.get(MAILBOX_KEY, "")))
        self._labels: FixtureLabels = FixtureLabels(self._messages)
        self._owner: MailAddress = MailAddress(spec.address)
        self._sent: list[MailBody] = []
        self._gone: set[str] = set()
        self._seen: dict[str, bool] = {}
        self._flagged: dict[str, bool] = {}
        self._written_ns: int | None = None

    def _messages(self) -> list[FixtureMessage]:
        try:
            written_ns = self._path.stat().st_mtime_ns
            messages = Mailbox.model_validate_json(self._path.read_text()).messages
        except (OSError, ValueError) as exc:
            raise MailUnavailableError(f"the fixture mailbox can't be read: {exc}") from exc
        if self._written_ns not in (None, written_ns):
            self._forget_changes()
        self._written_ns = written_ns
        return messages

    def _forget_changes(self) -> None:
        self._labels.forget_changes()
        self._sent.clear()
        self._gone.clear()
        self._seen.clear()
        self._flagged.clear()

    def _inbox(self) -> list[MailBody]:
        return [
            MailBody(
                header=MailHeader(
                    uid=m.uid,
                    server_id=m.uid,
                    sender=MailAddress(m.sender, m.sender_name),
                    subject=m.subject,
                    received_at=m.received_at,
                    to=(self._owner,),
                    snippet=" ".join(m.text.split())[:_SNIPPET_CHARS],
                    message_id=f"<{m.uid}@fixture.invalid>",
                    seen=self._seen.get(m.uid, m.seen),
                    flagged=self._flagged.get(m.uid, False),
                    labels=self._labels.on(m),
                ),
                text=m.text,
            )
            for m in self._messages()
            if m.uid not in self._gone
        ]

    async def _folder(self, folder: str) -> list[MailBody]:
        if folder == _INBOX:
            return self._inbox()
        if folder == _SENT:
            return self._sent
        if any(label.id == folder for label in await self._labels.all()):
            return [
                body
                for body in self._inbox()
                if any(label.id == folder for label in body.header.labels)
            ]
        raise MailError(f"no such folder: {folder!r}")

    def capabilities(self) -> TransportCapabilities:
        return TransportCapabilities(flags=True)

    async def probe(self) -> None:
        _ = self._inbox()

    async def list_folders(self) -> list[MailFolder]:
        return [
            MailFolder(id=_INBOX, name=_INBOX, role=ROLE_INBOX, total=len(self._inbox())),
            MailFolder(id=_SENT, name=_SENT, role=ROLE_SENT, total=len(self._sent)),
        ]

    def labels(self) -> LabelStore:
        return self._labels

    async def list_messages(
        self, folder: str, *, limit: int = 50, known: Collection[str] = ()
    ) -> list[MailHeader]:
        newest = [body.header for body in await self._folder(folder)][-limit:][::-1]
        return [header for header in newest if header.uid not in known]

    async def check(self, folder: str, uids: Sequence[str]) -> dict[str, MessageState | None]:
        there = {
            body.header.uid: MessageState(body.header.seen, body.header.flagged, body.header.labels)
            for body in await self._folder(folder)
        }
        return {uid: there.get(uid) for uid in uids}

    async def fetch(self, folder: str, uid: str) -> MailBody:
        for body in await self._folder(folder):
            if body.header.uid == uid:
                return body
        raise MailError("that message is no longer on the server")

    async def send(self, message: OutgoingMail) -> str:
        uid = f"sent-{len(self._sent) + 1}"
        message_id = f"<{uid}@fixture.invalid>"
        header = MailHeader(
            uid=uid,
            sender=self._owner,
            subject=message.subject,
            to=message.to,
            cc=message.cc,
            message_id=message_id,
            in_reply_to=message.in_reply_to,
            seen=True,
        )
        self._sent.append(MailBody(header=header, text=message.body))
        return message_id

    async def flag(
        self, folder: str, uid: str, *, seen: bool | None = None, flagged: bool | None = None
    ) -> None:
        _ = await self.fetch(folder, uid)
        if seen is not None:
            self._seen[uid] = seen
        if flagged is not None:
            self._flagged[uid] = flagged

    async def move(self, folder: str, uid: str, destination: str) -> None:
        raise MailUnsupportedError(f"this account cannot move {folder}/{uid} to {destination}")

    async def delete(self, folder: str, uid: str) -> None:
        _ = await self.fetch(folder, uid)
        self._gone.add(uid)

    async def close(self) -> None:
        return None
