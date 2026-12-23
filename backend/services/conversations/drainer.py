"""The write-behind drainer's persistence: how each queued job lands in the database."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import override

from sqlalchemy import delete
from sqlmodel import Session, col

from core.db import in_session
from models.conversation import Conversation, Message

from .core import StoreCore
from .list_columns import fill_list_columns
from .rows import EmbedJob, PersistJob, defer_fk

logger = logging.getLogger(__name__)


class DrainerMixin(StoreCore):
    _save_failed_listener: Callable[[str], None] | None = None

    def set_save_failed_listener(self, listener: Callable[[str], None] | None) -> None:
        """Replace the callback given the conversation id when a write is dropped for good.
        It runs on the drainer's task or as the store stops, so it must not block."""
        self._save_failed_listener = listener

    @override
    async def _persist(self, job: PersistJob) -> None:
        if self._cache.get(job.conversation_id) is not job.tree:
            pass  # Deleted since, and perhaps restored: a held tree leaves the cache no other way.
        else:
            await self._persist_kind(job)
            if job.moves_listing:
                # Told again: the listing reads the last activity from the row just written.
                self._listed(job.conversation_id)
        # Deliberately not in a `finally`: a raise here is retried by the worker, and
        # the conversation must stay pinned across those attempts. A job that exhausts
        # its retries releases through `_on_drop` instead.
        self._release(job)

    async def _persist_kind(self, job: PersistJob) -> None:
        if job.kind == "messages":
            await self._persist_messages(job)
        elif job.kind == "active_leaf":
            await self._persist_active_leaf(job)
        elif job.kind == "delete":
            await self._persist_delete(job)
        elif job.kind == "pin":
            await self._persist_pin(job)
        elif job.kind == "unblock":
            await self._persist_unblock(job)
        elif job.kind == "block":
            await self._persist_block(job)
        elif job.kind == "amend":
            await self._persist_amend(job)

    async def _persist_messages(self, job: PersistJob) -> None:
        def work(session: Session) -> None:
            # Deleted while queued: do not resurrect it as orphaned message rows.
            conversation = session.get(Conversation, job.conversation_id)
            if conversation is None:
                return
            for row in job.rows:
                session.add(
                    Message(
                        id=row.id,
                        conversation_id=job.conversation_id,
                        parent_id=row.parent_id,
                        seq=row.seq,
                        kind=row.kind,
                        text=self._vault.encrypt_str(row.text),
                        blob=self._vault.encrypt_str(row.blob),
                        attachment_ids=row.attachment_ids,
                        blocked_reason=row.blocked_reason,
                        compacted=row.compacted,
                        compacted_through=row.compacted_through,
                        llm_ms=row.llm_ms,
                        ttft_ms=row.ttft_ms,
                        tool_ms=row.tool_ms,
                    )
                )
            conversation.active_leaf_id = job.active_leaf_id
            conversation.model = job.model
            conversation.updated_at = datetime.now(UTC)
            fill_list_columns(session, self._vault, conversation)

        await in_session(self._engine, work)
        if texts := [(row.id, row.text) for row in job.rows if row.text.strip()]:
            self._vectors.submit(EmbedJob(job.conversation_id, texts))

    async def _persist_active_leaf(self, job: PersistJob) -> None:
        def work(session: Session) -> None:
            conversation = session.get(Conversation, job.conversation_id)
            if conversation is not None:
                conversation.active_leaf_id = job.active_leaf_id
                conversation.model = job.model
                conversation.updated_at = datetime.now(UTC)

        await in_session(self._engine, work)

    async def _persist_delete(self, job: PersistJob) -> None:
        def work(session: Session) -> None:
            conversation = session.get(Conversation, job.conversation_id)
            if conversation is None:
                return
            if job.deleted_ids:
                defer_fk(session)  # remove the subtree in one statement, FK-safe
                _ = session.exec(delete(Message).where(col(Message.id).in_(job.deleted_ids)))
            conversation.active_leaf_id = job.active_leaf_id
            conversation.model = job.model
            conversation.updated_at = datetime.now(UTC)
            fill_list_columns(session, self._vault, conversation)

        await in_session(self._engine, work)

    async def _persist_pin(self, job: PersistJob) -> None:
        def work(session: Session) -> None:
            # No updated_at bump: a pin is a bookmark, not activity.
            row = session.get(Message, job.message_id) if job.message_id else None
            if row is not None:
                row.pinned = job.pinned

        await in_session(self._engine, work)

    async def _persist_unblock(self, job: PersistJob) -> None:
        def work(session: Session) -> None:
            # No updated_at bump: retiring a stop marker is bookkeeping, and the resuming
            # turn floats the conversation itself.
            row = session.get(Message, job.message_id) if job.message_id else None
            if row is not None:
                row.blocked_reason = None

        await in_session(self._engine, work)

    async def _persist_block(self, job: PersistJob) -> None:
        def work(session: Session) -> None:
            # FIFO behind the prompt's insert, so the row exists and that insert moved
            # `updated_at`.
            row = session.get(Message, job.message_id) if job.message_id else None
            if row is not None:
                row.blocked_reason = job.blocked_reason

        await in_session(self._engine, work)

    async def _persist_amend(self, job: PersistJob) -> None:
        def work(session: Session) -> None:
            # FIFO behind the request's insert, so the row exists.
            row = session.get(Message, job.message_id) if job.message_id else None
            if row is not None and job.blob is not None:
                row.blob = self._vault.encrypt_str(job.blob)

        await in_session(self._engine, work)

    @override
    def _on_drop(self, job: PersistJob, exc: Exception) -> None:
        logger.error(
            "permanently failed to persist %s for conversation %s (%d rows, %d deletes): %s",
            job.kind,
            job.conversation_id,
            len(job.rows),
            len(job.deleted_ids),
            exc,
        )
        # Terminal: release the pin or the conversation stays resident forever.
        # A write for a thread deleted since was never going to land, so there is nothing to tell.
        current = self._cache.get(job.conversation_id) is job.tree
        self._release(job)
        if current and self._save_failed_listener is not None:
            try:
                self._save_failed_listener(job.conversation_id)
            except Exception:
                logger.exception("save-failed listener raised for %s", job.conversation_id)
