"""Listing and lookup: the sidebar summaries, counts, titles and the sweep's candidate query."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import override

from sqlalchemy import func, or_
from sqlmodel import Session, col, select

from core.db import in_session
from models.conversation import Conversation, Message
from services.projects import project_clause

from .core import StoreCore
from .list_columns import (
    StoredMessages,
    clip_preview,
    fill_list_columns,
    preview_if_readable,
    read_messages,
)
from .reading import path_tip
from .records import ConversationSummaryView


def _unfilled_messages(
    session: Session, conversations: Sequence[Conversation]
) -> dict[str, StoredMessages]:
    """The fallback for rows whose list columns are still null: their message rows, read."""
    return read_messages(session, [c.id for c in conversations if c.message_count is None])


class ListingMixin(StoreCore):
    def _summarize(
        self, conversation: Conversation, unfilled: StoredMessages | None
    ) -> ConversationSummaryView:
        """Build a listing summary, preferring the in-memory tree's active-path
        count + preview + model (exact for the visible thread, and ahead of the DB
        by the write-behind drainer) over the row's own columns, which count every branch.
        ``unfilled`` stands in for the columns of a row that lacks them. Runs outside the DB
        session — only touches the vault + cache."""
        cached = self._cache.get(conversation.id)
        if cached is not None:
            path = cached.active_path()
            # A compaction checkpoint is bookkeeping, not a message.
            count = sum(not node.compacted for node in path)
            preview, model = path_tip(path)
        else:
            model = conversation.model
            if unfilled is not None:
                count, sealed = unfilled.total, unfilled.newest_text_enc
            else:
                count, sealed = conversation.message_count or 0, conversation.last_preview_enc
            # One damaged message must not take the whole list down.
            preview = preview_if_readable(self._vault, sealed)
        return ConversationSummaryView(
            id=conversation.id,
            title=self._open_title(conversation),
            created_at=conversation.created_at,
            updated_at=conversation.updated_at,
            message_count=count,
            preview=clip_preview(preview) if preview else None,
            work_summary=self._open_work_summary(conversation),
            model=model,
            project_id=conversation.project_id,
            agent_name=conversation.agent_name,
            parent_id=conversation.parent_id,
            private=conversation.private,
        )

    async def list_conversations(
        self,
        owner_id: str,
        *,
        visible_projects: tuple[str | None, ...] | None = None,
        include_private: bool = True,
    ) -> list[ConversationSummaryView]:
        """Owner's conversations, newest-updated first, with a derived count +
        preview. The durable rows are the base; an active conversation's in-memory
        tree overrides count/preview so a just-sent turn shows immediately.

        ``visible_projects`` is the project scope (``services.projects``); ``None`` — the
        default — means no filtering, which is what every non-route caller wants."""

        def work(session: Session) -> list[tuple[Conversation, StoredMessages | None]]:
            query = (
                select(Conversation)
                .where(Conversation.owner_id == owner_id)
                .where(col(Conversation.ephemeral).is_(False))
            )
            if not include_private:
                query = query.where(col(Conversation.private).is_(False))
            scope = project_clause(Conversation.project_id, visible_projects)
            if scope is not None:
                query = query.where(scope)
            conversations = session.exec(query.order_by(col(Conversation.updated_at).desc())).all()
            unfilled = _unfilled_messages(session, conversations)
            return [(c, unfilled.get(c.id)) for c in conversations]

        rows = await in_session(self._engine, work)
        return [self._summarize(*row) for row in rows]

    async def count_conversations(self, owner_id: str, *, include_private: bool = True) -> int:
        """How many conversations the owner has — a scalar count that loads no
        rows or previews (the overview readout, not the listing). Conversations
        are persisted on creation, so this is accurate the moment a turn starts."""

        def work(session: Session) -> int:
            query = (
                select(func.count())
                .select_from(Conversation)
                .where(Conversation.owner_id == owner_id)
                .where(col(Conversation.ephemeral).is_(False))
            )
            if not include_private:
                query = query.where(col(Conversation.private).is_(False))
            return session.exec(query).one()

        return await in_session(self._engine, work)

    @override
    async def get_summary(
        self, conversation_id: str, owner_id: str
    ) -> ConversationSummaryView | None:
        """A single conversation's listing summary, or None if it isn't owned by
        ``owner_id``. Reads one thread's rows, not the whole corpus."""

        def work(session: Session) -> tuple[Conversation, StoredMessages | None] | None:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None or conversation.owner_id != owner_id:
                return None
            return conversation, _unfilled_messages(session, [conversation]).get(conversation_id)

        result = await in_session(self._engine, work)
        if result is None:
            return None
        return self._summarize(*result)

    async def unfilled_ids(self, *, after: str, limit: int) -> list[str]:
        """Threads whose row lacks the list's columns, any owner's, in id order past ``after``."""

        def work(session: Session) -> list[str]:
            return list(
                session.exec(
                    select(Conversation.id)
                    .where(col(Conversation.message_count).is_(None), Conversation.id > after)
                    .order_by(Conversation.id)
                    .limit(limit)
                ).all()
            )

        return await in_session(self._engine, work)

    async def fill_unfilled(self, conversation_ids: Collection[str]) -> None:
        """Fill the list's columns of those threads that still lack them, in one transaction."""

        def work(session: Session) -> None:
            for conversation in session.exec(
                select(Conversation).where(
                    col(Conversation.id).in_(conversation_ids),
                    col(Conversation.message_count).is_(None),
                )
            ).all():
                fill_list_columns(session, self._vault, conversation)

        await in_session(self._engine, work)

    async def titles(
        self, conversation_ids: list[str], owner_id: str, *, include_private: bool = True
    ) -> dict[str, str]:
        """The titles of the owner's conversations among ``conversation_ids``, keyed by id.

        Untitled threads, ids the owner doesn't have and, unless ``include_private``,
        private threads are absent. This is deliberately
        narrower than :meth:`get_summary` — no message count, no last-message preview, and
        one query for the whole set. The runs listing wants a name per run and nothing
        else; asking for a full summary per run made it read every thread's rows.
        """
        wanted = list(dict.fromkeys(conversation_ids))
        if not wanted:
            return {}

        def work(session: Session) -> list[Conversation]:
            return list(
                session.exec(
                    select(Conversation).where(
                        Conversation.owner_id == owner_id,
                        col(Conversation.id).in_(wanted),
                    )
                ).all()
            )

        rows = await in_session(self._engine, work)
        shown = (row for row in rows if include_private or not row.private)
        opened = ((row.id, self._open_title(row)) for row in shown)
        return {cid: title for cid, title in opened if title is not None}

    async def work_summary_candidates(
        self,
        owner_id: str,
        *,
        idle_before: datetime,
        limit: int,
        min_messages: int = 2,
        exclude: Collection[str] = (),
    ) -> list[str]:
        """Ids of threads whose work summary is worth (re)writing — the sweep's whole query.

        Three conditions, and each drops work the model should never be asked to do. The
        thread has been quiet since ``idle_before``, because a summary of a conversation
        still in flight is out of date before it is stored. Its summary is **stale** — never
        written, or written before the thread last spoke — so an idle thread costs nothing
        on every sweep after its first. And it has at least ``min_messages`` messages, since
        a thread holding one unanswered prompt has no work to account for and would produce
        a summary that only restates its own title.

        Ordered by most recently active and capped at ``limit``: a first sweep over a large
        workspace would otherwise queue one model call per thread the operator has ever
        opened, and the threads they are plausibly about to re-enter are the recent ones.
        Ephemeral threads are excluded like they are from every listing — nothing renders a
        band over a compare pane. Ids in ``exclude`` are left out before the cap applies.
        """
        if limit <= 0:
            return []

        def work(session: Session) -> list[str]:
            # Correlated, not a `GROUP BY` over the whole table joined in. The grouped
            # form aggregates every message the operator has ever sent on every sweep —
            # a minute-by-minute full scan to learn the count for the handful of threads
            # that pass the filters below, most passes finding nothing to do at all.
            # Correlated, it runs per surviving row against the `conversation_id` index.
            message_count = (
                select(func.count())
                .select_from(Message)
                .where(Message.conversation_id == Conversation.id)
                .scalar_subquery()
            )
            query = (
                select(Conversation.id)
                .where(Conversation.owner_id == owner_id)
                .where(col(Conversation.ephemeral).is_(False))
                .where(col(Conversation.id).not_in(exclude))
                .where(Conversation.updated_at < idle_before)
                .where(message_count >= min_messages)
                .where(
                    or_(
                        col(Conversation.work_summary_at).is_(None),
                        col(Conversation.work_summary_at) < Conversation.updated_at,
                    )
                )
                .order_by(col(Conversation.updated_at).desc())
                .limit(limit)
            )
            return list(session.exec(query).all())

        return await in_session(self._engine, work)
