"""The local inbox cache (`EMAIL-5`, `XC-PERF-4`) — sealed mail, in the clear enough to list.

Listings are answered from ``mail_messages``, since asking the provider takes seconds. The
remote mailbox stays authoritative: rows are reconciled to it by ``(account, folder, uid)``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from sqlalchemy import Engine
from sqlmodel import Session, col, select
from sqlmodel.sql.expression import SelectOfScalar

from core.db import in_session
from core.exceptions import NotFoundError
from core.vault import Vault
from models._fields import utcnow

from ..models import MailAccount, MailDraft, MailMessage
from .copies import copies_of, join_copies, one_per_email, share_reading
from .drafts import KIND_SUGGESTED
from .message_rows import MessageDetail, MessageRows, MessageView
from .models import MailBody, MailHeader, MailLabel, MessageState, by_name
from .quoting import split_body
from .recent_edits import RecentEdits

_ON_ACTIVE_ACCOUNT = col(MailMessage.account_id).in_(
    select(MailAccount.id).where(col(MailAccount.enabled).is_(True))
)


def _in_folder(account_id: str, folder: str) -> SelectOfScalar[MailMessage]:
    return select(MailMessage).where(
        MailMessage.account_id == account_id, MailMessage.folder == folder
    )


def _forget(session: Session, row: MailMessage) -> None:
    suggested = select(MailDraft).where(
        MailDraft.in_reply_to_id == row.id, MailDraft.kind == KIND_SUGGESTED
    )
    for draft in session.exec(suggested).all():
        session.delete(draft)
    session.delete(row)


class MailCache:
    def __init__(self, engine: Engine, vault: Vault) -> None:
        self._engine: Engine = engine
        self._rows: MessageRows = MessageRows(vault)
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
                    row = self._rows.new(owner_id, account_id, folder, header, now)
                    share_reading(copies_of(session, row), row)
                    fresh.append(row.id)
                else:
                    # Flags and labels change remotely; content doesn't.
                    row.seen = header.seen
                    row.flagged = header.flagged
                    row.labels_enc = self._rows.seal_labels(header.labels)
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
            row.body_enc = self._rows.seal(body.text)
            row.reply_text_enc = self._rows.seal(parts.reply)
            row.quoted_text_enc = self._rows.seal(parts.quoted)
            row.signature_enc = self._rows.seal(parts.signature)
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
            row.summary_enc = self._rows.seal(summary)
            row.urgency = urgency
            row.tags = list(tags)
            row.spam = spam
            row.implied_events_enc = self._rows.seal(
                json.dumps(implied_events) if implied_events else None
            )
            row.triaged_at = utcnow()
            session.add(row)
            for copy in copies_of(session, row):
                share_reading([row], copy)
                session.add(copy)

        await in_session(self._engine, work)

    async def set_flags(
        self, message_id: str, *, seen: bool | None = None, flagged: bool | None = None
    ) -> None:
        def work(session: Session) -> None:
            row = session.get(MailMessage, message_id)
            if row is None:
                return
            for copy in (row, *copies_of(session, row)):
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
                    join_copies(session, row)
                carried = self._rows.labels(row)
                if (state.seen, state.flagged, state.labels) != (row.seen, row.flagged, carried):
                    row.seen = state.seen
                    row.flagged = state.flagged
                    row.labels_enc = self._rows.seal_labels(state.labels)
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
            for copy in (row, *copies_of(session, row)):
                if copy.folder in lost:
                    _forget(session, copy)
                    continue
                carried = {label.id: label for label in self._rows.labels(copy)}
                carried |= {label.id: label for label in add}
                kept = by_name(label for label in carried.values() if label.id not in lost)
                copy.labels_enc = self._rows.seal_labels(kept)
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
                carried = self._rows.labels(row)
                followed = by_name(
                    new for label in carried if (new := changes.get(label.id, label)) is not None
                )
                if followed != carried:
                    row.labels_enc = self._rows.seal_labels(followed)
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
            for copy in (row, *(copies_of(session, row) if everywhere else ())):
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
            where = [one_per_email(*where)]

        def work(session: Session) -> list[MailMessage]:
            # The uid keeps emails received in the same second in one order.
            newest = (col(MailMessage.received_at).desc(), col(MailMessage.uid).desc())
            query = select(MailMessage).where(*where).order_by(*newest).limit(limit)
            return list(session.exec(query).all())

        return [self._rows.view(row) for row in await in_session(self._engine, work)]

    async def get(self, owner_id: str, message_id: str) -> MessageDetail:
        return self._rows.detail(await self.row_for(owner_id, message_id))

    async def row_for(self, owner_id: str, message_id: str) -> MailMessage:
        """The raw row — for callers that need the provider coordinates (account, folder,
        uid) to act on the remote mailbox."""

        def work(session: Session) -> MailMessage | None:
            row = session.get(MailMessage, message_id)
            return row if row is not None and row.owner_id == owner_id else None

        row = await in_session(self._engine, work)
        if row is None:
            raise NotFoundError(f"no such message: {message_id}")
        return row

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
                    one_per_email(
                        col(MailMessage.owner_id) == owner_id,
                        col(MailMessage.triaged_at).is_(None),
                        _ON_ACTIVE_ACCOUNT,
                    )
                )
                .order_by(col(MailMessage.received_at))
                .limit(limit)
            )
            return list(session.exec(query).all())

        return [self._rows.detail(row) for row in await in_session(self._engine, work)]
