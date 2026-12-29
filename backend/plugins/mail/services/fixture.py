"""A mailbox read from a file, with no server behind it.

For the dev instance only: the eval suite's mail scenarios need a mailbox whose contents
are known and whose sends go nowhere. ``MailService`` offers the provider only when
``HEPHAESTUS_MAIL_FIXTURE`` is set, so the operator's instance can never be given an
account of this kind.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import ClassVar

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
    OutgoingMail,
    TransportCapabilities,
)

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


class FixtureTransport:
    """Implements :class:`~plugins.mail.services.transport.MailTransport` over one file.

    The file is read on every call, so a reseed shows up without a restart. Sends, flags
    and deletes are kept in memory, reach nothing, and are gone on restart."""

    def __init__(self, spec: AccountSpec) -> None:
        self._path: Path = Path(str(spec.config.get(MAILBOX_KEY, "")))
        self._owner: MailAddress = MailAddress(spec.address)
        self._sent: list[MailBody] = []
        self._gone: set[str] = set()
        self._seen: dict[str, bool] = {}
        self._flagged: dict[str, bool] = {}

    def _inbox(self) -> list[MailBody]:
        try:
            mailbox = Mailbox.model_validate_json(self._path.read_text())
        except (OSError, ValueError) as exc:
            raise MailUnavailableError(f"the fixture mailbox can't be read: {exc}") from exc
        return [
            MailBody(
                header=MailHeader(
                    uid=m.uid,
                    sender=MailAddress(m.sender, m.sender_name),
                    subject=m.subject,
                    received_at=m.received_at,
                    to=(self._owner,),
                    snippet=" ".join(m.text.split())[:_SNIPPET_CHARS],
                    message_id=f"<{m.uid}@fixture.invalid>",
                    seen=self._seen.get(m.uid, m.seen),
                    flagged=self._flagged.get(m.uid, False),
                    labels=m.labels,
                ),
                text=m.text,
            )
            for m in mailbox.messages
            if m.uid not in self._gone
        ]

    def _folder(self, folder: str) -> list[MailBody]:
        if folder == _INBOX:
            return self._inbox()
        if folder == _SENT:
            return self._sent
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

    async def list_messages(
        self, folder: str, *, limit: int = 50, since_uid: str | None = None
    ) -> list[MailHeader]:
        headers = [body.header for body in self._folder(folder)]
        if since_uid is not None:
            seen = [h.uid for h in headers]
            headers = headers[seen.index(since_uid) + 1 :] if since_uid in seen else headers
        return headers[-limit:][::-1]

    async def fetch(self, folder: str, uid: str) -> MailBody:
        for body in self._folder(folder):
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
