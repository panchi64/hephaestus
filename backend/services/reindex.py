"""Re-embed memories, the cross-chat index, and the corpus when the embedding model
changes.

Changing the ``embedding`` role strands every existing vector: EMB-2 segregates by
model, so prior memories, chat messages, and corpus chunks drop to keyword-only recall
until they're re-embedded into the new space. This coordinator runs that heal in the
background — off the request path — and exposes a small status so the UI can show
progress and signal that recall is partially degraded until it finishes.

A single reindex runs at a time per process; a fresh trigger supersedes an in-flight
one (the latest embedding model wins). It is best-effort: a degraded embedder or a
failure leaves vectors as they are, to be lifted by the next trigger or startup
backfill.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

from core.exceptions import DegradedCapabilityError, NotFoundError
from core.tasks import STOP_TIMEOUT_S, cancel_and_wait
from services.embeddings import EmbeddingSpecSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReindexStatus:
    """A snapshot the UI renders: what the last/current reindex is doing."""

    state: str  # idle | running | done | degraded | error
    memories: int  # memories re-embedded in the current/last run
    messages: int  # chat messages re-embedded in the current/last run
    chunks: int = 0  # corpus chunks re-embedded in the current/last run
    detail: str | None = None
    completed_at: datetime | None = None
    #: How far a running reindex is: rows dealt with, of the rows it found to do.
    done: int = 0
    total: int = 0


class MemoryReembedder(Protocol):
    """The slice of the memory store a reindex heals."""

    async def count_stale(self, owner_id: str, *, current_model: str | None = None) -> int: ...

    async def reembed(
        self,
        owner_id: str,
        *,
        current_model: str | None = None,
        batch_size: int = 64,
        on_progress: Callable[[int], None] | None = None,
    ) -> int: ...


class MessageReindexer(Protocol):
    """The slice of the conversation store a reindex heals."""

    async def count_stale(
        self, owner_id: str, *, current_model: str | None = None, include_private: bool = True
    ) -> int: ...

    async def reindex_embeddings(
        self,
        owner_id: str,
        *,
        current_model: str | None = None,
        batch_size: int = 64,
        include_private: bool = True,
        on_progress: Callable[[int], None] | None = None,
    ) -> int: ...


class ChunkReembedder(Protocol):
    """The slice of the corpus chunk store a reindex heals."""

    async def count_stale(
        self, owner_id: str, *, current_model: str | None = None, include_private: bool = True
    ) -> int: ...

    async def reembed(
        self,
        owner_id: str,
        source_id: str | None = None,
        *,
        source_kind: str | None = None,
        current_model: str | None = None,
        batch_size: int = 64,
        include_private: bool = True,
        on_progress: Callable[[int], None] | None = None,
    ) -> int: ...


class EmbeddingReindexer:
    def __init__(
        self,
        registry: EmbeddingSpecSource,
        memory: MemoryReembedder,
        conversations: MessageReindexer,
        chunks: ChunkReembedder,
    ) -> None:
        self._registry: EmbeddingSpecSource = registry
        self._memory: MemoryReembedder = memory
        self._conversations: MessageReindexer = conversations
        self._chunks: ChunkReembedder = chunks
        self._status: ReindexStatus = ReindexStatus(state="idle", memories=0, messages=0)
        self._task: asyncio.Task[None] | None = None

    def status(self) -> ReindexStatus:
        return self._status

    def trigger(self, owner_id: str) -> None:
        """Start (or restart) a background reindex. A new trigger supersedes an
        in-flight one so the most recently chosen embedding model is the one we
        converge on."""
        if self._task is not None and not self._task.done():
            _ = self._task.cancel()
        # Reflect "running" synchronously so the POST response (and an immediate
        # status poll) shows the just-started run, not the prior terminal state.
        self._status = ReindexStatus(state="running", memories=0, messages=0)
        self._task = asyncio.create_task(self.run(owner_id))

    async def shutdown(self) -> None:
        await cancel_and_wait(self._task, STOP_TIMEOUT_S)

    async def run(self, owner_id: str) -> None:
        self._status = ReindexStatus(state="running", memories=0, messages=0)
        try:
            spec = await self._registry.resolve_embedding_spec(owner_id)
        except DegradedCapabilityError, NotFoundError:
            # No embedding model, or its endpoint was deleted out from under us —
            # a terminal, non-"running" state so the UI stops polling/spinning.
            self._status = ReindexStatus(
                state="degraded",
                memories=0,
                messages=0,
                detail="no Search & memory model configured",
            )
            return
        model = spec.model
        try:
            # The status is read whether or not the Private area is open, so its counts
            # never include private rows.
            memories_due = await self._memory.count_stale(owner_id, current_model=model)
            messages_due = await self._conversations.count_stale(
                owner_id, current_model=model, include_private=False
            )
            chunks_due = await self._chunks.count_stale(
                owner_id, current_model=model, include_private=False
            )
            self._status = replace(self._status, total=memories_due + messages_due + chunks_due)

            memories = await self._memory.reembed(
                owner_id, current_model=model, on_progress=self._stage(0, memories_due)
            )
            before = memories_due
            messages = await self._conversations.reindex_embeddings(
                owner_id,
                current_model=model,
                include_private=False,
                on_progress=self._stage(before, messages_due),
            )
            before += messages_due
            chunks = await self._chunks.reembed(
                owner_id,
                current_model=model,
                include_private=False,
                on_progress=self._stage(before, chunks_due),
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("embedding reindex failed")
            self._status = ReindexStatus(
                state="error", memories=0, messages=0, detail="reindex failed"
            )
            return
        self._status = ReindexStatus(
            state="done",
            memories=memories,
            messages=messages,
            chunks=chunks,
            completed_at=datetime.now(UTC),
            done=self._status.total,
            total=self._status.total,
        )
        logger.info(
            "embedding reindex: re-embedded %d memories, %d messages, %d chunks",
            memories,
            messages,
            chunks,
        )

    def _stage(self, before: int, due: int) -> Callable[[int], None]:
        """Where a stage reports its progress. ``before`` rows belong to the stages already
        over, whatever they skipped, and rows added since the count don't pass ``due``."""
        self._status = replace(self._status, done=before)

        def report(embedded: int) -> None:
            self._status = replace(self._status, done=before + min(embedded, due))

        return report
