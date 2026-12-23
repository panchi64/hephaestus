"""Embedding backfill and reindex over persisted messages."""

from __future__ import annotations

from typing import override

from sqlmodel import Session, col, func, select

from core.db import in_session
from models.conversation import Conversation, Message
from services.embeddings import ProgressReport, embed_and_seal_rows, needs_embedding

from .core import StoreCore
from .rows import EmbedJob


class EmbeddingMixin(StoreCore):
    @override
    async def _embed_stored(self, job: EmbedJob) -> None:
        """Give a stored turn its vectors. Best-effort: one left without them is found by
        keyword, and :meth:`backfill_embeddings` lifts it at the next start."""
        if self._embedder is None:
            return
        owner_id = await self.owner_of(job.conversation_id)
        if owner_id is None:
            return
        _ = await embed_and_seal_rows(
            engine=self._engine,
            vault=self._vault,
            embedder=self._embedder,
            owner_id=owner_id,
            model_cls=Message,
            pending=job.texts,
        )

    async def backfill_embeddings(self, owner_id: str, *, batch_size: int = 64) -> int:
        """Lift messages with *no* vector into the index — the startup backlog case
        (persisted before an embedding endpoint existed). The NULL-only slice of
        :meth:`reindex_embeddings`."""
        return await self.reindex_embeddings(owner_id, current_model=None, batch_size=batch_size)

    async def count_stale(
        self, owner_id: str, *, current_model: str | None = None, include_private: bool = True
    ) -> int:
        """The most messages :meth:`reindex_embeddings` would report embedding: it skips the
        blank ones, which can't be told apart without opening them."""

        def work(session: Session) -> int:
            query = (
                select(func.count())
                .select_from(Message)
                .join(Conversation, col(Message.conversation_id) == Conversation.id)
                .where(Conversation.owner_id == owner_id, needs_embedding(Message, current_model))
            )
            if not include_private:
                query = query.where(col(Conversation.private).is_(False))
            return session.exec(query).one()

        return await in_session(self._engine, work)

    async def reindex_embeddings(
        self,
        owner_id: str,
        *,
        current_model: str | None = None,
        batch_size: int = 64,
        include_private: bool = True,
        on_progress: ProgressReport | None = None,
    ) -> int:
        """Best-effort: (re-)embed content-bearing messages whose vector is missing,
        or — when ``current_model`` is given — was produced by a different model than
        the one now configured. The latter is the heal path after the operator changes
        the embedding model: EMB-2 segregates vectors by model, so stale vectors fall
        back to keyword search until re-embedded into the current space. Returns how
        many were embedded; without ``include_private`` private threads are embedded all
        the same but left out of that number. A no-op when the embedder is unavailable, so
        a backlog stays keyword-searchable until an embedder exists, then this lifts it."""
        if self._embedder is None:
            return 0

        def pending(session: Session) -> list[tuple[str, str, bool]]:
            query = (
                select(Message.id, Message.text, Conversation.private)
                .join(Conversation, col(Message.conversation_id) == Conversation.id)
                .where(Conversation.owner_id == owner_id, needs_embedding(Message, current_model))
            )
            rows = session.exec(query).all()
            return [(rid, self._vault.decrypt_str(text), private) for rid, text, private in rows]

        rows = await in_session(self._engine, pending)
        items: list[tuple[str, str]] = []
        uncounted: list[tuple[str, str]] = []
        for rid, text, private in rows:
            if text.strip():
                (uncounted if private and not include_private else items).append((rid, text))
        assert self._embedder is not None  # guarded at the top of this method
        return await embed_and_seal_rows(
            engine=self._engine,
            vault=self._vault,
            embedder=self._embedder,
            owner_id=owner_id,
            model_cls=Message,
            pending=items,
            batch_size=batch_size,
            uncounted=uncounted,
            on_progress=on_progress,
        )
