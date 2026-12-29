"""The local inbox cache (`EMAIL-5`, `XC-PERF-4`) — sealed mail, in the clear enough to list.

Listings are answered from ``mail_messages``, since asking the provider takes seconds. The
remote mailbox stays authoritative: rows are reconciled to it by ``(account, folder, uid)``.

This module owns the **seal/open boundary** for mail content: rows go in encrypted and
come out as :class:`MessageView` / :class:`MessageDetail`. Callers above never see a
``_enc`` column, and nothing below here touches the vault.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from pydantic import TypeAdapter
from sqlalchemy import ColumnElement, Engine, func
from sqlmodel import Session, col, select
from sqlmodel.sql.expression import SelectOfScalar

from core.db import in_session
from core.exceptions import NotFoundError
from core.vault import Vault
from models._fields import utcnow

from ..models import MailAccount, MailDraft, MailMessage
from .drafts import KIND_SUGGESTED
from .models import MailAddress, MailBody, MailHeader, MailLabel, MessageState, by_name
from .quoting import split_body
from .recent_edits import RecentEdits

_STRINGS = TypeAdapter(list[str])
_LABELS = TypeAdapter(tuple[MailLabel, ...])
_EVENTS = TypeAdapter(list[dict[str, object]])

#: What reading and triaging an email leaves on its row.
_READING = (
    "body_enc",
    "reply_text_enc",
    "quoted_text_enc",
    "signature_enc",
    "summary_enc",
    "implied_events_enc",
    "urgency",
    "spam",
    "tags",
    "triaged_at",
)

_ON_ACTIVE_ACCOUNT = col(MailMessage.account_id).in_(
    select(MailAccount.id).where(col(MailAccount.enabled).is_(True))
)

logger = logging.getLogger(__name__)


def _in_folder(account_id: str, folder: str) -> SelectOfScalar[MailMessage]:
    return select(MailMessage).where(
        MailMessage.account_id == account_id, MailMessage.folder == folder
    )


def _copies(session: Session, row: MailMessage) -> list[MailMessage]:
    """The same email cached under the account's other folders and labels, going by the
    server's id for it."""
    if not row.server_id:
        return []
    same = select(MailMessage).where(
        MailMessage.account_id == row.account_id,
        MailMessage.server_id == row.server_id,
        MailMessage.id != row.id,
    )
    return list(session.exec(same).all())


def _share_reading(copies: list[MailMessage], row: MailMessage) -> None:
    """Give a new row what was already read and triaged on a copy of it, so that listing a
    label doesn't spend a model call on each email under it."""
    read = next((copy for copy in copies if copy.triaged_at is not None), None)
    if read is None:
        return
    for field in _READING:
        setattr(row, field, getattr(read, field))


def _join_copies(session: Session, row: MailMessage) -> None:
    """Even out what was read and triaged between a row that just got its server id and the
    copies that turned out to have."""
    group = [row, *_copies(session, row)]
    for member in group:
        if member.triaged_at is None:
            _share_reading(group, member)
            session.add(member)


def _one_per_email(*where: ColumnElement[bool]) -> ColumnElement[bool]:
    """Of the rows matching ``where``, one for each email: the same one can be cached under
    several folders and labels."""
    email = func.coalesce(MailMessage.server_id, MailMessage.id)
    first = select(func.min(MailMessage.id)).where(*where).group_by(MailMessage.account_id, email)
    return col(MailMessage.id).in_(first)


def _forget(session: Session, row: MailMessage) -> None:
    suggested = select(MailDraft).where(
        MailDraft.in_reply_to_id == row.id, MailDraft.kind == KIND_SUGGESTED
    )
    for draft in session.exec(suggested).all():
        session.delete(draft)
    session.delete(row)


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


class MailCache:
    def __init__(self, engine: Engine, vault: Vault) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault
        self._edits: RecentEdits = RecentEdits()

    # --- writes ---------------------------------------------------------------

    async def upsert_headers(
        self, owner_id: str, account_id: str, folder: str, headers: list[MailHeader]
    ) -> list[str]:
        """Reconcile ``headers`` into the cache. Returns the ids of rows that are **new**
        — the backlog triage works through, so a re-sync of already-seen mail doesn't
        re-spend model calls on it."""
        if not headers:
            return []
        now = utcnow()

        def work(session: Session) -> list[str]:
            existing = {row.uid: row for row in session.exec(_in_folder(account_id, folder)).all()}
            fresh: list[str] = []
            for header in headers:
                row = existing.get(header.uid)
                if row is None:
                    row = self._new_row(owner_id, account_id, folder, header, now)
                    _share_reading(_copies(session, row), row)
                    fresh.append(row.id)
                else:
                    # Flags and labels change remotely; content doesn't.
                    row.seen = header.seen
                    row.flagged = header.flagged
                    row.labels_enc = self._seal_labels(header.labels)
                    row.cached_at = now
                session.add(row)
            return fresh

        return await in_session(self._engine, work)

    async def store_body(self, message_id: str, body: MailBody) -> None:
        """Seal a fetched body onto its cached row, with the `EMAIL-4` split alongside so
        the separation is computed once at ingest rather than per render."""
        parts = split_body(body.text)

        def work(session: Session) -> None:
            row = session.get(MailMessage, message_id)
            if row is None:
                return
            row.body_enc = self._seal(body.text)
            row.reply_text_enc = self._seal(parts.reply)
            row.quoted_text_enc = self._seal(parts.quoted)
            row.signature_enc = self._seal(parts.signature)
            row.has_attachments = bool(body.attachments) or row.has_attachments
            row.cached_at = utcnow()
            session.add(row)

        await in_session(self._engine, work)

    async def apply_triage(
        self,
        message_id: str,
        *,
        summary: str | None,
        urgency: str,
        tags: list[str],
        spam: bool,
        implied_events: list[dict[str, object]] | None = None,
    ) -> None:
        """Stamp one email's triage verdicts (`EMAIL-2`) and implied events (`EMAIL-4`),
        wherever it is cached."""

        def work(session: Session) -> None:
            row = session.get(MailMessage, message_id)
            if row is None:
                return
            row.summary_enc = self._seal(summary)
            row.urgency = urgency
            row.tags = list(tags)
            row.spam = spam
            row.implied_events_enc = self._seal(
                json.dumps(implied_events) if implied_events else None
            )
            row.triaged_at = utcnow()
            session.add(row)
            for copy in _copies(session, row):
                _share_reading([row], copy)
                session.add(copy)

        await in_session(self._engine, work)

    async def set_flags(
        self, message_id: str, *, seen: bool | None = None, flagged: bool | None = None
    ) -> None:
        def work(session: Session) -> None:
            row = session.get(MailMessage, message_id)
            if row is None:
                return
            for copy in (row, *_copies(session, row)):
                if seen is not None:
                    copy.seen = seen
                if flagged is not None:
                    copy.flagged = flagged
                session.add(copy)
                self._edits.note(copy.id)

        await in_session(self._engine, work)

    async def reconcile(
        self,
        account_id: str,
        folder: str,
        states: Mapping[str, MessageState | None],
        *,
        asked_at: float,
    ) -> None:
        """Bring a folder's cached messages in line with what the server said about them,
        dropping the ones it said are gone. ``asked_at`` is when it was asked, on the
        monotonic clock: a message changed here since then keeps the newer change."""

        def work(session: Session) -> None:
            for row in session.exec(_in_folder(account_id, folder)).all():
                if row.uid not in states or self._edits.since(row.id, asked_at):
                    continue
                state = states[row.uid]
                if state is None:
                    _forget(session, row)
                    continue
                if state.server_id is not None and row.server_id is None:
                    row.server_id = state.server_id
                    _join_copies(session, row)
                carried = self._open_labels(row.labels_enc)
                if (state.seen, state.flagged, state.labels) != (row.seen, row.flagged, carried):
                    row.seen = state.seen
                    row.flagged = state.flagged
                    row.labels_enc = self._seal_labels(state.labels)
                    row.cached_at = utcnow()
                session.add(row)

        await in_session(self._engine, work)

    async def change_labels(
        self, message_id: str, *, add: Sequence[MailLabel], remove: Sequence[MailLabel]
    ) -> None:
        """Change a message's labels wherever it is cached. The copy listed under a label it
        lost goes."""
        lost = {label.id for label in remove}

        def work(session: Session) -> None:
            row = session.get(MailMessage, message_id)
            if row is None:
                return
            for copy in (row, *_copies(session, row)):
                if copy.folder in lost:
                    _forget(session, copy)
                    continue
                carried = {label.id: label for label in self._open_labels(copy.labels_enc)}
                carried |= {label.id: label for label in add}
                kept = by_name(label for label in carried.values() if label.id not in lost)
                copy.labels_enc = self._seal_labels(kept)
                session.add(copy)
                self._edits.note(copy.id)

        await in_session(self._engine, work)

    async def relabel(self, account_id: str, changes: Mapping[str, MailLabel | None]) -> None:
        """Follow labels that were renamed, or deleted where the change is ``None``, by their
        old id."""

        def work(session: Session) -> None:
            cached = session.exec(
                select(MailMessage).where(MailMessage.account_id == account_id)
            ).all()
            taken = {(row.folder, row.uid) for row in cached}
            for row in cached:
                listed_under = changes.get(row.folder)
                if row.folder in changes and listed_under is None:
                    _forget(session, row)
                    continue
                if listed_under is not None and listed_under.id != row.folder:
                    if (listed_under.id, row.uid) in taken:
                        _forget(session, row)
                        continue
                    row.folder = listed_under.id
                carried = self._open_labels(row.labels_enc)
                followed = by_name(
                    new for label in carried if (new := changes.get(label.id, label)) is not None
                )
                if followed != carried:
                    row.labels_enc = self._seal_labels(followed)
                    self._edits.note(row.id)
                session.add(row)

        await in_session(self._engine, work)

    async def forget(self, message_id: str, *, everywhere: bool = False) -> None:
        """Drop a message with the replies suggested for it, and with ``everywhere`` its copies
        under other folders and labels. A reply the operator wrote stays."""

        def work(session: Session) -> None:
            row = session.get(MailMessage, message_id)
            if row is None:
                return
            for copy in (row, *(_copies(session, row) if everywhere else ())):
                _forget(session, copy)

        await in_session(self._engine, work)

    async def forget_account(self, account_id: str) -> None:
        """Drop an account's cached messages and the replies suggested for them. Drafts the
        operator wrote stay."""

        def work(session: Session) -> None:
            suggested = select(MailDraft).where(
                MailDraft.account_id == account_id, MailDraft.kind == KIND_SUGGESTED
            )
            for draft in session.exec(suggested).all():
                session.delete(draft)
            cached = select(MailMessage).where(MailMessage.account_id == account_id)
            for row in session.exec(cached).all():
                session.delete(row)

        await in_session(self._engine, work)

    # --- reads ----------------------------------------------------------------

    async def list_messages(
        self,
        owner_id: str,
        *,
        account_id: str | None = None,
        folder: str | None = None,
        limit: int = 50,
        unread_only: bool = False,
        include_spam: bool = False,
        active_only: bool = False,
    ) -> list[MessageView]:
        """Newest-first page of cached messages; ``active_only`` leaves out paused accounts.
        Without a ``folder``, an email cached under several is listed once."""
        where = [col(MailMessage.owner_id) == owner_id]
        if account_id is not None:
            where.append(col(MailMessage.account_id) == account_id)
        if active_only:
            where.append(_ON_ACTIVE_ACCOUNT)
        if folder is not None:
            where.append(col(MailMessage.folder) == folder)
        if unread_only:
            where.append(col(MailMessage.seen).is_(False))
        if not include_spam:
            where.append(col(MailMessage.spam).is_(False))
        if folder is None:
            where = [_one_per_email(*where)]

        def work(session: Session) -> list[MailMessage]:
            # The uid keeps emails received in the same second in one order.
            newest = (col(MailMessage.received_at).desc(), col(MailMessage.uid).desc())
            query = select(MailMessage).where(*where).order_by(*newest).limit(limit)
            return list(session.exec(query).all())

        return [self._to_view(row) for row in await in_session(self._engine, work)]

    async def get(self, owner_id: str, message_id: str) -> MessageDetail:
        row = await self._row(owner_id, message_id)
        return self._to_detail(row)

    async def row_for(self, owner_id: str, message_id: str) -> MailMessage:
        """The raw row — for callers that need the provider coordinates (account, folder,
        uid) to act on the remote mailbox."""
        return await self._row(owner_id, message_id)

    async def known_uids(self, account_id: str, folder: str) -> list[str]:
        """The uids cached for a folder, most recently received first."""

        def work(session: Session) -> list[str]:
            query = _in_folder(account_id, folder).order_by(col(MailMessage.received_at).desc())
            return [row.uid for row in session.exec(query).all()]

        return await in_session(self._engine, work)

    async def untriaged(self, owner_id: str, *, limit: int = 20) -> list[MessageDetail]:
        """Emails that have never been triaged (`EMAIL-2`), each once, oldest first so a
        backlog drains in arrival order. Paused accounts wait until they are resumed."""

        def work(session: Session) -> list[MailMessage]:
            query = (
                select(MailMessage)
                .where(
                    _one_per_email(
                        col(MailMessage.owner_id) == owner_id,
                        col(MailMessage.triaged_at).is_(None),
                        _ON_ACTIVE_ACCOUNT,
                    )
                )
                .order_by(col(MailMessage.received_at))
                .limit(limit)
            )
            return list(session.exec(query).all())

        return [self._to_detail(row) for row in await in_session(self._engine, work)]

    # --- internals -------------------------------------------------------------

    async def _row(self, owner_id: str, message_id: str) -> MailMessage:
        def work(session: Session) -> MailMessage | None:
            row = session.get(MailMessage, message_id)
            return row if row is not None and row.owner_id == owner_id else None

        row = await in_session(self._engine, work)
        if row is None:
            raise NotFoundError(f"no such message: {message_id}")
        return row

    def _new_row(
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
            from_name_enc=self._seal(header.sender.name),
            to_enc=self._seal_addresses(header.to),
            cc_enc=self._seal_addresses(header.cc),
            subject_enc=self._seal(header.subject),
            snippet_enc=self._seal(header.snippet),
            labels_enc=self._seal_labels(header.labels),
            received_at=header.received_at or now,
            seen=header.seen,
            flagged=header.flagged,
            has_attachments=header.has_attachments,
            size_bytes=header.size_bytes,
            cached_at=now,
        )

    def _seal(self, value: str | None) -> str | None:
        return self._vault.encrypt_str(value) if value else None

    def _seal_addresses(self, addresses: tuple[MailAddress, ...]) -> str | None:
        return self._seal(json.dumps([a.address for a in addresses])) if addresses else None

    def _seal_labels(self, labels: tuple[MailLabel, ...]) -> str | None:
        return self._seal(_LABELS.dump_json(labels).decode()) if labels else None

    def _open_labels(self, token: str | None) -> tuple[MailLabel, ...]:
        raw = self._open(token)
        return _LABELS.validate_json(raw) if raw else ()

    def _open(self, token: str | None) -> str | None:
        return self._vault.decrypt_str(token) if token else None

    def _open_list(self, token: str | None) -> tuple[str, ...]:
        raw = self._open(token)
        return tuple(_STRINGS.validate_json(raw)) if raw else ()

    def _to_view(self, row: MailMessage) -> MessageView:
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
            labels=self._open_labels(row.labels_enc),
            server_id=row.server_id,
        )

    def _to_detail(self, row: MailMessage) -> MessageDetail:
        body = self._open(row.body_enc) or ""
        events = self._open(row.implied_events_enc)
        return MessageDetail(
            message=self._to_view(row),
            body=body,
            reply_text=self._open(row.reply_text_enc) or body,
            quoted_text=self._open(row.quoted_text_enc),
            signature=self._open(row.signature_enc),
            cc=self._open_list(row.cc_enc),
            implied_events=tuple(_EVENTS.validate_json(events)) if events else (),
        )
