"""The seal/open boundary for mail content: provider headers go into ``mail_messages`` encrypted
and come out as :class:`MessageView` / :class:`MessageDetail`. No caller sees a ``_enc`` column.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from pydantic import TypeAdapter

from core.vault import Vault

from ..models import MailMessage
from .models import MailAddress, MailHeader, MailLabel

_STRINGS = TypeAdapter(list[str])
_LABELS = TypeAdapter(tuple[MailLabel, ...])
_EVENTS = TypeAdapter(list[dict[str, object]])


@dataclass(frozen=True, slots=True)
class MessageView:
    """A cached message as the inbox list shows it — no full body."""

    id: str
    account_id: str
    folder: str
    uid: str
    from_address: str
    from_name: str | None
    to: tuple[str, ...]
    subject: str
    snippet: str
    received_at: datetime
    seen: bool
    flagged: bool
    has_attachments: bool
    urgency: str
    tags: tuple[str, ...]
    spam: bool
    summary: str | None
    thread_id: str | None = None
    message_id: str | None = None
    labels: tuple[MailLabel, ...] = ()
    server_id: str | None = None

    def same_email(self, other: MessageView) -> bool:
        """Whether both are one email, which can be cached under several folders."""
        if self.server_id is None:
            return self.id == other.id
        return (self.account_id, self.server_id) == (other.account_id, other.server_id)


@dataclass(frozen=True, slots=True)
class MessageDetail:
    """A cached message opened for reading — adds the body and its `EMAIL-4` split."""

    message: MessageView
    body: str
    reply_text: str
    quoted_text: str | None
    signature: str | None
    cc: tuple[str, ...] = ()
    implied_events: tuple[dict[str, object], ...] = ()


class MessageRows:
    """Seals what goes into a message's row, and opens what comes out."""

    def __init__(self, vault: Vault) -> None:
        self._vault: Vault = vault

    def new(
        self, owner_id: str, account_id: str, folder: str, header: MailHeader, now: datetime
    ) -> MailMessage:
        return MailMessage(
            owner_id=owner_id,
            account_id=account_id,
            folder=folder,
            uid=header.uid,
            server_id=header.server_id,
            thread_id=header.thread_id,
            message_id=header.message_id,
            in_reply_to=header.in_reply_to,
            from_address_enc=self._vault.encrypt_str(header.sender.address),
            from_name_enc=self.seal(header.sender.name),
            to_enc=self._seal_addresses(header.to),
            cc_enc=self._seal_addresses(header.cc),
            subject_enc=self.seal(header.subject),
            snippet_enc=self.seal(header.snippet),
            labels_enc=self.seal_labels(header.labels),
            received_at=header.received_at or now,
            seen=header.seen,
            flagged=header.flagged,
            has_attachments=header.has_attachments,
            size_bytes=header.size_bytes,
            cached_at=now,
        )

    def view(self, row: MailMessage) -> MessageView:
        return MessageView(
            id=row.id,
            account_id=row.account_id,
            folder=row.folder,
            uid=row.uid,
            from_address=self._vault.decrypt_str(row.from_address_enc),
            from_name=self._open(row.from_name_enc),
            to=self._open_list(row.to_enc),
            subject=self._open(row.subject_enc) or "",
            snippet=self._open(row.snippet_enc) or "",
            received_at=row.received_at,
            seen=row.seen,
            flagged=row.flagged,
            has_attachments=row.has_attachments,
            urgency=row.urgency,
            tags=tuple(row.tags or ()),
            spam=row.spam,
            summary=self._open(row.summary_enc),
            thread_id=row.thread_id,
            message_id=row.message_id,
            labels=self.labels(row),
            server_id=row.server_id,
        )

    def detail(self, row: MailMessage) -> MessageDetail:
        body = self._open(row.body_enc) or ""
        events = self._open(row.implied_events_enc)
        return MessageDetail(
            message=self.view(row),
            body=body,
            reply_text=self._open(row.reply_text_enc) or body,
            quoted_text=self._open(row.quoted_text_enc),
            signature=self._open(row.signature_enc),
            cc=self._open_list(row.cc_enc),
            implied_events=tuple(_EVENTS.validate_json(events)) if events else (),
        )

    def labels(self, row: MailMessage) -> tuple[MailLabel, ...]:
        raw = self._open(row.labels_enc)
        return _LABELS.validate_json(raw) if raw else ()

    def seal(self, value: str | None) -> str | None:
        return self._vault.encrypt_str(value) if value else None

    def seal_labels(self, labels: tuple[MailLabel, ...]) -> str | None:
        return self.seal(_LABELS.dump_json(labels).decode()) if labels else None

    def _seal_addresses(self, addresses: tuple[MailAddress, ...]) -> str | None:
        return self.seal(json.dumps([a.address for a in addresses])) if addresses else None

    def _open(self, token: str | None) -> str | None:
        return self._vault.decrypt_str(token) if token else None

    def _open_list(self, token: str | None) -> tuple[str, ...]:
        raw = self._open(token)
        return tuple(_STRINGS.validate_json(raw)) if raw else ()
