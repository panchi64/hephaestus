"""Adapter wrappers — plug the existing rich stores into the corpus seam.

The whole point of ADAPTER-UNIFIED: ``MemoryStore`` and ``ConversationSearch`` already
do hybrid recall over their own encrypted tables, so they enroll into the corpus
**untouched, zero migration** — a thin wrapper translates their hit shape to
:class:`CorpusHit` and their counts to :class:`SourceStatus`. They embed on their own
write path, so ``reindex`` delegates to each store's existing re-embed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, override

import numpy as np

from core.exceptions import NotFoundError
from core.settings_sections import SettingsSection
from services.conversation_search import ConversationSearch
from services.corpus.adapter import (
    CorpusDocument,
    CorpusHit,
    SourceAdapter,
    SourceStatus,
    resting_status,
)
from services.memory import MemoryStore


class ThreadStore(Protocol):
    """The slice of the conversation store the threads source reads and heals."""

    async def count_conversations(self, owner_id: str, *, include_private: bool = True) -> int: ...

    async def reindex_embeddings(
        self,
        owner_id: str,
        *,
        current_model: str | None = None,
        batch_size: int = 64,
        include_private: bool = True,
    ) -> int: ...


class MemoryAdapter(SourceAdapter):
    """Long-term memory as a corpus source — wraps :class:`MemoryStore`."""

    source_kind: str = "memory"
    SOURCE_ID: str = "surf-memory"

    def __init__(self, store: MemoryStore) -> None:
        self._store: MemoryStore = store

    @override
    async def retrieve(
        self,
        owner_id: str,
        query: str,
        query_vec: np.ndarray | None,
        query_model: str | None,
        query_tokens: set[str],
        *,
        limit: int,
        since: datetime | None = None,
        include_private: bool = False,
    ) -> list[CorpusHit]:
        # MemoryStore.recall embeds + hybrid-fuses internally, so it takes the raw query
        # string (not the index's pre-computed vector). Its hits come back ranked; the
        # index fuses this list with the others by rank.
        hits = await self._store.recall(owner_id, query, limit=limit, since=since)
        return [
            CorpusHit(
                gid=f"{self.SOURCE_ID}:{hit.memory.id}",
                source_id=self.SOURCE_ID,
                ref=hit.memory.id,
                text=hit.memory.content,
                score=hit.score,
                matched_by=hit.matched_by,
                at=hit.memory.created_at,
                title="Memory",
            )
            for hit in hits
        ]

    @override
    async def read(
        self, owner_id: str, ref: str, *, include_private: bool = False
    ) -> CorpusDocument | None:
        try:
            memory = await self._store.get(owner_id, ref)
        except NotFoundError:
            return None
        return CorpusDocument(title="Memory", text=memory.content, at=memory.created_at)

    @override
    async def status(self, owner_id: str, *, include_private: bool = False) -> SourceStatus:
        count = await self._store.count(owner_id)
        return SourceStatus(
            source_id=self.SOURCE_ID,
            kind="surface",
            label="Memory",
            doc_count=count,
            status=resting_status(count),
            last_indexed_at=None,
            settings_section=SettingsSection.MEMORY,
        )

    @override
    async def reindex(
        self, owner_id: str, *, current_model: str | None = None, include_private: bool = False
    ) -> int:
        del include_private  # memories have no private rows
        return await self._store.reembed(owner_id, current_model=current_model)


class ConversationAdapter(SourceAdapter):
    """Cross-chat history as a corpus source — wraps :class:`ConversationSearch`."""

    source_kind: str = "conversations"
    SOURCE_ID: str = "surf-conversations"

    def __init__(self, search: ConversationSearch, store: ThreadStore) -> None:
        self._search: ConversationSearch = search
        self._store: ThreadStore = store

    @override
    async def retrieve(
        self,
        owner_id: str,
        query: str,
        query_vec: np.ndarray | None,
        query_model: str | None,
        query_tokens: set[str],
        *,
        limit: int,
        since: datetime | None = None,
        include_private: bool = False,
    ) -> list[CorpusHit]:
        # ConversationSearch.search embeds + hybrid-fuses internally; it takes the raw
        # query and returns hits already ranked (one per conversation).
        hits = await self._search.search(
            owner_id, query, limit=limit, since=since, include_private=include_private
        )
        return [
            CorpusHit(
                gid=f"{self.SOURCE_ID}:{hit.conversation_id}",
                source_id=self.SOURCE_ID,
                ref=hit.conversation_id,
                text=hit.snippet,
                score=hit.score,
                matched_by=hit.matched_by,
                at=hit.updated_at,
                title=hit.title or "(untitled thread)",
                private=hit.private,
            )
            for hit in hits
        ]

    @override
    async def read(
        self, owner_id: str, ref: str, *, include_private: bool = False
    ) -> CorpusDocument | None:
        transcript = await self._search.read(owner_id, ref, include_private=include_private)
        if transcript is None:
            return None
        return CorpusDocument(title=transcript.title or "(untitled thread)", text=transcript.text)

    @override
    async def status(self, owner_id: str, *, include_private: bool = False) -> SourceStatus:
        count = await self._store.count_conversations(owner_id, include_private=include_private)
        return SourceStatus(
            source_id=self.SOURCE_ID,
            kind="surface",
            label="Threads",
            doc_count=count,
            status=resting_status(count),
            last_indexed_at=None,
            href="/chat",
        )

    @override
    async def reindex(
        self, owner_id: str, *, current_model: str | None = None, include_private: bool = False
    ) -> int:
        return await self._store.reindex_embeddings(
            owner_id, current_model=current_model, include_private=include_private
        )
