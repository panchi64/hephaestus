"""Long-term memory — store, recall by meaning, and manage memories.

The capability behind `MEM-*`. A memory is a file in the memory folder
(``services/memory_files.py``), which the agent edits like any other file; the
``memories`` table is the sealed index over those files, brought in line before every
read (:meth:`MemoryStore.sync`) and keyed by file name. Recall is **hybrid**: cosine over
embeddings (the "by meaning" path) and BM25 (the keyword path), fused with Reciprocal Rank
Fusion on the memory-only :mod:`services.recall_index`.
This satisfies `MEM-2`'s "recall by meaning, keyword fallback" in one pass: a memory with
no vector contributes through the keyword signal alone. Pinned memories reach the agent
through its instructions (`MEM-4`, ``tools/memory.memory_catalog_instructions``), so recall
ranks them like any other.

Embeddings are compared **only within the same model/space** (`EMB-2`): a memory
embedded by a different model than the current one falls back to sparse, so a
model change degrades recall rather than corrupting it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Hashable
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from typing import override

import numpy as np
from sqlalchemy import Engine, func
from sqlmodel import Session, col, select

from core.db import get_owned, in_session
from core.exceptions import DegradedCapabilityError, NotFoundError
from core.vault import Vault, VaultLocked
from models.memory import Memory
from services.embeddings import (
    Embedder,
    ProgressReport,
    decode_vector,
    embed_and_seal_rows,
    embed_query,
    encode_vector,
    needs_embedding,
)
from services.memory_files import MemoryFile, MemoryFolder, is_file_id, render
from services.ranking import cosine as _cosine
from services.ranking import tokens as _tokens
from services.recall_index import ID_BATCH, Collection, Doc, Loaded, Query, RecallIndex


@dataclass(frozen=True)
class MemoryView:
    """A decrypted memory for listing/editing (content in the clear to the owner)."""

    id: str
    content: str
    description: str
    pinned: bool
    created_at: datetime
    updated_at: datetime
    has_embedding: bool


@dataclass(frozen=True)
class MemoryCatalog:
    """The pinned memories as ``(id, description)`` pairs, how many memories are not listed,
    and the agent's ``MEMORY.md`` index."""

    pinned: list[tuple[str, str]]
    others: int
    index: str | None = None


@dataclass(frozen=True)
class RecallHit:
    memory: MemoryView
    score: float
    # How it surfaced: semantic (dense only), keyword (sparse only), or both.
    matched_by: str
    #: Cosine similarity to the query, or None when it had no comparable embedding.
    similarity: float | None = None


@dataclass(frozen=True)
class DuplicateGroup:
    """Near-duplicate memories an audit flags for consolidation (`MEM-3`)."""

    memory_ids: list[str]
    similarity: float


#: How much of a memory's first line stands in for a description it was saved without.
DESCRIPTION_FALLBACK_CHARS = 80


class MemoryCollection(Collection[None]):
    name: str = "memories"

    @override
    def signature(self, session: Session, owner_id: str) -> Hashable:
        stmt = (
            select(Memory.embedding_model, func.count(), func.max(Memory.updated_at))
            .where(Memory.owner_id == owner_id)
            .group_by(col(Memory.embedding_model))
        )
        return frozenset(session.exec(stmt).all())

    @override
    def stamps(self, session: Session, owner_id: str) -> dict[str, Hashable]:
        stmt = select(Memory.id, Memory.updated_at, Memory.embedding_model).where(
            Memory.owner_id == owner_id
        )
        return {mid: (at, model) for mid, at, model in session.exec(stmt).all()}

    @override
    def load(
        self, session: Session, vault: Vault, owner_id: str, ids: list[str]
    ) -> list[Loaded[None]]:
        rows = session.exec(select(Memory).where(col(Memory.id).in_(ids))).all()
        return [
            Loaded(
                Doc(row.id, row.created_at, None),
                vault.decrypt_str(row.content_enc),
                decode_vector(vault, row.embedding_enc) if row.embedding_enc else None,
                row.embedding_model,
            )
            for row in rows
        ]


class MemoryStore:
    def __init__(
        self, engine: Engine, vault: Vault, embedder: Embedder, folder: MemoryFolder
    ) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault
        self._embedder: Embedder = embedder
        self._folder: MemoryFolder = folder
        self._sync_lock: asyncio.Lock = asyncio.Lock()
        self._index: RecallIndex = RecallIndex(engine, vault)
        self._collection: MemoryCollection = MemoryCollection()

    @property
    def folder(self) -> MemoryFolder:
        """The memory files, which the agent's computer mounts at ``~/memory``."""
        return self._folder

    @property
    def index(self) -> RecallIndex:
        """The recall index memories are searched through."""
        return self._index

    @property
    def embedder(self) -> Embedder:
        """The embedder for new memories and queries; assignable when the endpoint changes."""
        return self._embedder

    @embedder.setter
    def embedder(self, value: Embedder) -> None:
        self._embedder = value

    # --- the files and the index --------------------------------------------

    async def sync(self, owner_id: str) -> None:
        """Bring the index in line with the memory files.

        A row from before memory was files (or from a backup) is written out as a file
        first, keeping its vector. A file that changed is read again, and re-embedded when
        its text did; a row whose file is gone is dropped.

        Raises:
            VaultLocked: the index is sealed, and the memory folder sits in the locked volume.
        """
        if not self._vault.is_unlocked:
            raise VaultLocked("vault is locked")
        async with self._sync_lock:
            await self._export_rows(owner_id)
            stamps = await asyncio.to_thread(self._stamps)
            indexed = await in_session(self._engine, lambda s: self._indexed(s, owner_id))
            changed = [n for n, at in stamps.items() if _naive(indexed.get(n)) != _naive(at)]
            read = await asyncio.to_thread(lambda: [self._folder.read(n) for n in changed])
            files = [f for f in read if f is not None]
            current = await in_session(
                self._engine, lambda s: self._contents(s, [f.name for f in files])
            )
            vectors: dict[str, tuple[str | None, int | None, str | None]] = {}
            for memory in files:
                if current.get(memory.name) != memory.content:
                    vectors[memory.name] = await self._embed_for_storage(owner_id, memory.content)
            gone = [name for name in indexed if name not in stamps]

            def work(session: Session) -> None:
                for name in gone:
                    row = session.get(Memory, name)
                    if row is not None:
                        session.delete(row)
                for memory in files:
                    self._upsert(session, owner_id, memory, vectors.get(memory.name))

            await in_session(self._engine, work)

    def _stamps(self) -> dict[str, datetime]:
        return {
            name: at
            for name in self._folder.names()
            if (at := self._folder.stamp(name)) is not None
        }

    @staticmethod
    def _indexed(session: Session, owner_id: str) -> dict[str, datetime]:
        stmt = select(Memory.id, Memory.updated_at).where(Memory.owner_id == owner_id)
        return {mid: at for mid, at in session.exec(stmt).all() if is_file_id(mid)}

    def _contents(self, session: Session, names: list[str]) -> dict[str, str]:
        return {
            row.id: self._vault.decrypt_str(row.content_enc)
            for some in batched(names, ID_BATCH, strict=False)
            for row in session.exec(select(Memory).where(col(Memory.id).in_(some)))
        }

    def _upsert(
        self,
        session: Session,
        owner_id: str,
        memory: MemoryFile,
        vector: tuple[str | None, int | None, str | None] | None,
    ) -> None:
        row = session.get(Memory, memory.name)
        if row is None:
            row = Memory(
                id=memory.name, owner_id=owner_id, content_enc="", created_at=memory.created
            )
        row.content_enc = self._vault.encrypt_str(memory.content)
        row.description_enc = self._seal_description(memory.description)
        row.pinned = memory.pinned
        row.updated_at = memory.modified
        if vector is not None:
            row.embedding_model, row.embedding_dim, row.embedding_enc = vector
        session.add(row)

    async def _export_rows(self, owner_id: str) -> None:
        """Write each row that has no file yet out as one, and re-key it by its file."""

        def legacy(session: Session) -> list[Memory]:
            rows = session.exec(select(Memory).where(Memory.owner_id == owner_id)).all()
            return [row for row in rows if not is_file_id(row.id)]

        rows = await in_session(self._engine, legacy)
        for row in rows:
            content = self._vault.decrypt_str(row.content_enc)
            stated = self._vault.decrypt_str(row.description_enc) if row.description_enc else None
            name = await asyncio.to_thread(self._folder.free_name, stated or content)
            stamp = await asyncio.to_thread(
                self._folder.write, name, render(content, stated, row.pinned)
            )

            def rekey(session: Session, old: Memory = row, name: str = name, at: datetime = stamp):
                stored = session.get(Memory, old.id)
                if stored is None:
                    return
                session.add(
                    Memory(
                        id=name,
                        owner_id=owner_id,
                        content_enc=stored.content_enc,
                        description_enc=stored.description_enc,
                        embedding_enc=stored.embedding_enc,
                        embedding_model=stored.embedding_model,
                        embedding_dim=stored.embedding_dim,
                        pinned=stored.pinned,
                        created_at=stored.created_at,
                        updated_at=at,
                    )
                )
                session.delete(stored)

            await in_session(self._engine, rekey)

    # --- write path -------------------------------------------------------

    async def remember(
        self,
        owner_id: str,
        content: str,
        *,
        description: str | None = None,
        pinned: bool = False,
    ) -> MemoryView:
        """Store a memory as a new file. A blank ``description`` reads as the content's
        first line."""
        text = " ".join((description or "").split()) or None
        name = await asyncio.to_thread(self._folder.free_name, text or content)
        _ = await asyncio.to_thread(self._folder.write, name, render(content, text, pinned))
        await self.sync(owner_id)
        return await self.get(owner_id, name)

    async def update(
        self,
        owner_id: str,
        memory_id: str,
        *,
        content: str | None = None,
        description: str | None = None,
        pinned: bool | None = None,
    ) -> MemoryView:
        """Change what is given; a blank ``description`` falls back to the first line."""
        current = await self._file(owner_id, memory_id)
        stated = current.description if description is None else description
        text = render(
            current.content if content is None else content,
            " ".join((stated or "").split()) or None,
            current.pinned if pinned is None else pinned,
        )
        _ = await asyncio.to_thread(self._folder.write, memory_id, text)
        await self.sync(owner_id)
        return await self.get(owner_id, memory_id)

    async def delete(self, owner_id: str, memory_id: str) -> None:
        _ = await self._file(owner_id, memory_id)
        await asyncio.to_thread(self._folder.remove, memory_id)
        await self.sync(owner_id)

    async def delete_all(self, owner_id: str) -> int:
        """Delete every one of the owner's memories, pinned or not. Returns how many."""
        await self.sync(owner_id)
        names = await asyncio.to_thread(self._folder.names)
        for name in names:
            await asyncio.to_thread(self._folder.remove, name)
        await self.sync(owner_id)
        return len(names)

    async def consolidate(
        self,
        owner_id: str,
        keep_id: str,
        merge_ids: list[str],
        *,
        content: str,
        description: str,
        pinned: bool | None = None,
    ) -> MemoryView:
        """Rewrite ``keep_id`` as the merged memory and delete ``merge_ids``, in one commit.

        ``pinned=None`` pins the result if any of the merged memories was pinned.

        Raises:
            ValueError: ``merge_ids`` is empty or contains ``keep_id``.
            NotFoundError: one of the ids is not the owner's memory; nothing changes.
        """
        if not merge_ids:
            raise ValueError("nothing to merge")
        if keep_id in merge_ids:
            raise ValueError(f"{keep_id!r} is both kept and merged")
        ids = [keep_id, *dict.fromkeys(merge_ids)]
        files = [await self._file(owner_id, memory_id) for memory_id in ids]
        joined = any(f.pinned for f in files) if pinned is None else pinned
        text = render(content, " ".join(description.split()) or None, joined)
        _ = await asyncio.to_thread(self._folder.write, keep_id, text)
        for memory_id in ids[1:]:
            await asyncio.to_thread(self._folder.remove, memory_id)
        await self.sync(owner_id)
        return await self.get(owner_id, keep_id)

    # --- read path --------------------------------------------------------

    async def list_memories(self, owner_id: str) -> list[MemoryView]:
        """The chronological timeline, newest first (`MEM-1`)."""
        await self.sync(owner_id)

        def work(session: Session) -> list[MemoryView]:
            rows = session.exec(
                select(Memory)
                .where(Memory.owner_id == owner_id)
                .order_by(col(Memory.created_at).desc())
            ).all()
            return [self._view(row) for row in rows]

        return await in_session(self._engine, work)

    async def count(self, owner_id: str) -> int:
        """How many memories there are: the files, counted without reading them (the
        overview readout, not the timeline)."""
        del owner_id
        return len(await asyncio.to_thread(self._folder.names))

    async def get(self, owner_id: str, memory_id: str) -> MemoryView:
        await self.sync(owner_id)
        return self._view(await self._require(owner_id, memory_id))

    async def recall(
        self, owner_id: str, query: str, *, limit: int = 5, since: datetime | None = None
    ) -> list[RecallHit]:
        """Hybrid recall: dense (meaning) + sparse (keyword), fused.

        A degraded embedder (or a query that can't embed) collapses cleanly to
        keyword-only — the `MEM-2` fallback. ``since`` drops memories older than it."""
        await self.sync(owner_id)
        query_vec, query_model = await embed_query(self._embedder, owner_id, query)
        ranked = await self._index.search(
            self._collection,
            owner_id,
            Query(_tokens(query), query_vec, query_model),
            limit=limit,
            keep=None if since is None else lambda doc: doc.at is not None and doc.at >= since,
        )
        ids = [hit.doc.id for hit in ranked]

        def work(session: Session) -> list[RecallHit]:
            views = {
                row.id: self._view(row)
                for some in batched(ids, ID_BATCH, strict=False)
                for row in session.exec(
                    select(Memory).where(Memory.owner_id == owner_id, col(Memory.id).in_(some))
                )
            }
            return [
                RecallHit(
                    memory=views[hit.doc.id],
                    score=hit.score,
                    matched_by=hit.matched_by,
                    similarity=hit.dense,
                )
                for hit in ranked
                if hit.doc.id in views
            ]

        return await in_session(self._engine, work)

    async def catalog(self, owner_id: str, *, limit: int) -> MemoryCatalog:
        """The pinned memories' index lines, sorted by id so the block keeps its bytes while
        the set holds, and the agent's ``MEMORY.md``. Past ``limit`` the oldest pins drop
        out and are counted with the rest."""
        await self.sync(owner_id)
        index = await asyncio.to_thread(self._folder.index)

        def work(session: Session) -> MemoryCatalog:
            total = session.exec(
                select(func.count()).select_from(Memory).where(Memory.owner_id == owner_id)
            ).one()
            pinned = session.exec(
                select(Memory)
                .where(Memory.owner_id == owner_id, col(Memory.pinned).is_(True))
                .order_by(col(Memory.created_at).desc())
                .limit(limit)
            ).all()
            entries = sorted((row.id, self._description(row)) for row in pinned)
            return MemoryCatalog(pinned=entries, others=total - len(entries), index=index)

        return await in_session(self._engine, work)

    async def audit(self, owner_id: str, *, threshold: float = 0.92) -> list[DuplicateGroup]:
        """Flag near-duplicate memories for consolidation (`MEM-3`).

        Pairs whose embeddings exceed ``threshold`` cosine similarity are grouped.
        Detection only: merging or deleting is a separate, deliberate call."""
        await self.sync(owner_id)

        def work(session: Session) -> list[DuplicateGroup]:
            rows = session.exec(select(Memory).where(Memory.owner_id == owner_id)).all()
            embedded = [
                (
                    row.id,
                    row.embedding_model,
                    np.asarray(decode_vector(self._vault, row.embedding_enc), dtype=np.float64),
                )
                for row in rows
                if row.embedding_enc is not None
            ]
            return self._duplicate_groups(embedded, threshold)

        return await in_session(self._engine, work)

    async def count_stale(self, owner_id: str, *, current_model: str | None = None) -> int:
        """The most memories :meth:`reembed` would embed: it skips the blank ones, which
        can't be told apart without opening them."""
        await self.sync(owner_id)

        def work(session: Session) -> int:
            return session.exec(
                select(func.count())
                .select_from(Memory)
                .where(Memory.owner_id == owner_id, needs_embedding(Memory, current_model))
            ).one()

        return await in_session(self._engine, work)

    async def reembed(
        self,
        owner_id: str,
        *,
        current_model: str | None = None,
        batch_size: int = 64,
        on_progress: ProgressReport | None = None,
    ) -> int:
        """Re-embed memories whose vector is missing, or was produced by a model
        other than ``current_model`` — the heal path after the operator changes the
        embedding model. EMB-2 segregates vectors by model, so a stale vector silently
        falls back to keyword recall until this re-embeds it into the current space.
        Best-effort: a degraded embedder stops the run and leaves the rest for next
        time. Returns how many memories were re-embedded."""
        await self.sync(owner_id)

        def pending(session: Session) -> list[tuple[str, str]]:
            # Filter stale rows in SQL so only those that need re-embedding are
            # loaded and decrypted (not the whole table).
            rows = session.exec(
                select(Memory).where(
                    Memory.owner_id == owner_id, needs_embedding(Memory, current_model)
                )
            ).all()
            return [(row.id, self._vault.decrypt_str(row.content_enc)) for row in rows]

        rows = await in_session(self._engine, pending)
        items = [(rid, text) for rid, text in rows if text.strip()]
        return await embed_and_seal_rows(
            engine=self._engine,
            vault=self._vault,
            embedder=self._embedder,
            owner_id=owner_id,
            model_cls=Memory,
            pending=items,
            batch_size=batch_size,
            on_progress=on_progress,
        )

    # --- internals --------------------------------------------------------

    async def _embed_for_storage(
        self, owner_id: str, content: str
    ) -> tuple[str | None, int | None, str | None]:
        """Embed content for storage, best-effort. Returns (model, dim, enc_vector);
        all-None when the embedder is unavailable (the memory is still stored, and
        recalls for it fall back to keyword)."""
        try:
            batch = await self._embedder.embed(owner_id, [content])
        except DegradedCapabilityError:
            return None, None, None
        vector = batch.vectors[0]
        return batch.model, batch.dim, encode_vector(self._vault, vector)

    def _duplicate_groups(
        self, embedded: list[tuple[str, str | None, np.ndarray]], threshold: float
    ) -> list[DuplicateGroup]:
        groups: list[DuplicateGroup] = []
        used: set[str] = set()
        for i, (id_a, model_a, vec_a) in enumerate(embedded):
            if id_a in used:
                continue
            cluster = [id_a]
            best = 0.0
            for id_b, model_b, vec_b in embedded[i + 1 :]:
                if id_b in used or model_b != model_a:
                    continue
                sim = _cosine(vec_a, vec_b)
                if sim >= threshold:
                    cluster.append(id_b)
                    used.add(id_b)
                    best = max(best, sim)
            if len(cluster) > 1:
                used.add(id_a)
                groups.append(DuplicateGroup(memory_ids=cluster, similarity=best))
        return groups

    async def _require(self, owner_id: str, memory_id: str) -> Memory:
        return await get_owned(self._engine, Memory, memory_id, owner_id, what="memory")

    async def _file(self, owner_id: str, memory_id: str) -> MemoryFile:
        """The memory file ``memory_id`` names, once the index knows it as the owner's."""
        await self.sync(owner_id)
        _ = await self._require(owner_id, memory_id)
        found = await asyncio.to_thread(self._folder.read, memory_id)
        if found is None:
            raise NotFoundError(f"memory {memory_id!r} not found")
        return found

    def _seal_description(self, description: str | None) -> str | None:
        text = " ".join((description or "").split())
        return self._vault.encrypt_str(text) if text else None

    def _description(self, memory: Memory, content: str | None = None) -> str:
        if memory.description_enc is not None:
            return self._vault.decrypt_str(memory.description_enc)
        text = content if content is not None else self._vault.decrypt_str(memory.content_enc)
        lines = text.strip().splitlines()
        return lines[0].strip()[:DESCRIPTION_FALLBACK_CHARS] if lines else ""

    def _view(self, memory: Memory) -> MemoryView:
        content = self._vault.decrypt_str(memory.content_enc)
        return MemoryView(
            id=memory.id,
            content=content,
            description=self._description(memory, content),
            pinned=memory.pinned,
            created_at=memory.created_at,
            updated_at=memory.updated_at,
            has_embedding=memory.embedding_enc is not None,
        )


def _naive(at: datetime | None) -> datetime | None:
    """``at`` as naive UTC, as the index hands a stored time back."""
    if at is None or at.tzinfo is None:
        return at
    return at.astimezone(UTC).replace(tzinfo=None)
