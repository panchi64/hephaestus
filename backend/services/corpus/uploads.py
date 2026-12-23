"""The uploads source — index extracted upload text into the corpus.

The in-app counterpart to :class:`~services.corpus.documents.DocumentsAdapter`: where
that indexes document bodies, this indexes the **text extracted from uploaded files**
(the `UP-2` output) so the agent retrieves an upload's contents through the one
``corpus.retrieve`` tool. Only the extracted text is indexed — never the raw bytes —
and it's chunked and sealed into the shared ``corpus_chunk`` store exactly as documents
and folders are.

Each upload is its own ``source_id`` (the upload id) under the shared
``source_kind="uploads"``, so re-indexing a single upload (after the operator corrects
its extracted text) touches only that upload's chunks. Indexing runs on the same
lock-aware :class:`~core.worker.WriteBehindWorker` the documents source uses, and like
that source an index job **clears the upload's existing chunks before inserting** — a
correction that shortens the text must not strand orphan chunks.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import override

import numpy as np
from sqlalchemy import Engine, func, update
from sqlmodel import Session, col, select

from core.db import in_session
from core.worker import WriteBehindWorker
from models.corpus import CorpusChunk
from models.upload import Upload, select_private_ids
from services.chunking import chunk_text
from services.corpus.adapter import CorpusHit, SourceAdapter, SourceStatus, resting_status
from services.corpus.chunk_store import CorpusChunkStore


@dataclass(frozen=True)
class UploadIndexJob:
    """A queued (re)index of one upload's extracted text, drained off the request path.

    ``text`` is the current extracted text to index, or ``None`` for a removal
    (delete): either way the worker first clears the upload's existing chunks, then —
    when text is present — chunks, seals, and embeds it."""

    owner_id: str
    upload_id: str
    text: str | None


@dataclass(frozen=True)
class UploadExcludeJob:
    """A queued restamp of one upload's chunks' ``kb_excluded`` — the retroactive
    knowledge-base toggle. Routed through the same worker as (re)index/remove so it can
    never race a queued reindex of the same upload."""

    owner_id: str
    upload_id: str
    kb_excluded: bool


@dataclass(frozen=True)
class UploadCatchUpJob:
    """A queued index of an upload found at startup with text and no chunks. The text is read
    when the job runs, so a long list of them holds none of it in memory."""

    owner_id: str
    upload_id: str


# What the uploads worker drains.
UploadJob = UploadIndexJob | UploadExcludeJob | UploadCatchUpJob


class UploadsAdapter(SourceAdapter):
    source_kind: str = "uploads"
    SOURCE_ID: str = "surf-uploads"

    def __init__(
        self, engine: Engine, chunk_store: CorpusChunkStore, unlocked: asyncio.Event | None
    ) -> None:
        self._engine: Engine = engine
        self._chunks: CorpusChunkStore = chunk_store
        self._worker: WriteBehindWorker[UploadJob] = WriteBehindWorker(
            self._handle, name="corpus-uploads", unlocked=unlocked
        )

    async def start(self) -> None:
        await self._worker.start()
        await self._catch_up()

    async def _catch_up(self) -> None:
        """Queue every upload whose text never reached the index: the queue is in memory, so
        a process that ends early loses it, as does a backup import cut short."""

        def work(session: Session) -> list[UploadCatchUpJob]:
            indexed = select(CorpusChunk.id).where(
                CorpusChunk.source_kind == self.source_kind, CorpusChunk.source_id == Upload.id
            )
            rows = session.exec(
                select(Upload.owner_id, Upload.id).where(
                    col(Upload.has_text).is_(True), ~indexed.exists()
                )
            ).all()
            return [UploadCatchUpJob(owner_id, upload_id) for owner_id, upload_id in rows]

        for job in await in_session(self._engine, work):
            self._worker.submit(job)

    async def stop(self) -> None:
        await self._worker.stop()

    async def flush(self) -> None:
        """Wait until the index queue has drained."""
        await self._worker.join()

    # --- upload lifecycle (called by the UploadStore after extraction) --------

    def index_upload(self, owner_id: str, upload_id: str, text: str) -> None:
        """Queue a (re)index of one upload's extracted text. Idempotent: the job clears
        the upload's prior chunks before inserting the current ones, so first-extraction
        and a later correction share one path."""
        self._worker.submit(UploadIndexJob(owner_id, upload_id, text))

    def remove_upload(self, owner_id: str, upload_id: str) -> None:
        """Queue removal of an upload's chunks (delete). Routed through the worker so it
        can't race a still-queued index of the same upload."""
        self._worker.submit(UploadIndexJob(owner_id, upload_id, None))

    def set_excluded(self, owner_id: str, upload_id: str, value: bool) -> None:
        """Queue a restamp of the upload's chunks' ``kb_excluded`` — the retroactive
        knowledge-base toggle. Same worker as index/remove, so it serializes behind any
        queued reindex of this upload and can't be undone by one."""
        self._worker.submit(UploadExcludeJob(owner_id, upload_id, value))

    # --- adapter contract -------------------------------------------------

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
        # Private files stay out of ambient recall even with the area open, like private
        # summaries and reports; only the private chat holding them reaches them by id
        # (`CorpusIndex.retrieve`).
        return await self._chunks.retrieve(
            owner_id,
            self.source_kind,
            query_vec,
            query_model,
            query_tokens,
            limit=limit,
            exclude_source_ids=await self._private_ids(owner_id),
            since=since,
        )

    @override
    async def private_source_ids(self, owner_id: str, source_ids: list[str]) -> set[str]:
        return await self._private_ids(owner_id, source_ids)

    async def _private_ids(self, owner_id: str, among: list[str] | None = None) -> set[str]:
        def work(session: Session) -> set[str]:
            return set(session.exec(select_private_ids(owner_id, among)).all())

        return await in_session(self._engine, work)

    @override
    async def status(self, owner_id: str, *, include_private: bool = False) -> SourceStatus:
        def work(session: Session) -> int:
            query = select(func.count(func.distinct(CorpusChunk.source_id))).where(
                CorpusChunk.owner_id == owner_id, CorpusChunk.source_kind == self.source_kind
            )
            if not include_private:
                query = query.where(col(CorpusChunk.source_id).not_in(select_private_ids(owner_id)))
            return session.exec(query).one()

        count = await in_session(self._engine, work)
        return SourceStatus(
            source_id=self.SOURCE_ID,
            kind="surface",
            label="Uploads",
            doc_count=count,
            status=resting_status(count),
            last_indexed_at=None,
        )

    @override
    async def reindex(
        self, owner_id: str, *, current_model: str | None = None, include_private: bool = False
    ) -> int:
        return await self._chunks.reembed(
            owner_id,
            source_kind=self.source_kind,
            current_model=current_model,
            include_private=include_private,
        )

    # --- indexing ---------------------------------------------------------

    async def _handle(self, job: UploadJob) -> None:
        """The worker handler. An exclusion restamp is a clear-column flip; an index job
        clears the upload's existing chunks, then (when text is present) chunks, seals,
        and embeds it. Runs only while the vault is unlocked, since indexing seals text +
        vectors."""
        if isinstance(job, UploadExcludeJob):
            await self._chunks.set_excluded(job.owner_id, job.upload_id, job.kb_excluded)
            return
        text = await self._text_of(job) if isinstance(job, UploadCatchUpJob) else job.text
        await self._chunks.delete_source(job.owner_id, job.upload_id)
        if text is None:
            return  # removal — nothing to re-insert
        chunks = chunk_text(text)
        if not chunks:
            await self._mark_blank(job.upload_id)
            return
        # Stamp the upload's *current* exclusion onto the rebuilt chunks (read live, so a
        # reindex of an already-excluded file doesn't quietly re-admit it to the corpus).
        excluded = await self._is_excluded(job.owner_id, job.upload_id)
        _ = await self._chunks.upsert(
            job.owner_id,
            self.source_kind,
            job.upload_id,
            job.upload_id,
            chunks,
            kb_excluded=excluded,
        )
        _ = await self._chunks.reembed(job.owner_id, job.upload_id)

    async def _text_of(self, job: UploadCatchUpJob) -> str | None:
        def work(session: Session) -> str | None:
            return self._stored_text(session, job.upload_id)

        return await in_session(self._engine, work)

    def _stored_text(self, session: Session, upload_id: str) -> str | None:
        """An upload's text as it is stored now, without reading the file itself."""
        stored = select(Upload.extracted_text_enc).where(Upload.id == upload_id)
        sealed = session.exec(stored).first()
        return None if sealed is None else self._chunks.vault.decrypt_str(sealed)

    async def _mark_blank(self, upload_id: str) -> None:
        """Say that an upload has no text when all it has is blank, so the next start doesn't
        take it for one the index missed."""

        def work(session: Session) -> None:
            if not (self._stored_text(session, upload_id) or "").strip():
                blank = update(Upload).where(col(Upload.id) == upload_id).values(has_text=False)
                _ = session.exec(blank)

        await in_session(self._engine, work)

    async def _is_excluded(self, owner_id: str, upload_id: str) -> bool:
        """The upload row's authoritative ``kb_excluded`` (False if it's gone)."""

        def work(session: Session) -> bool:
            upload = session.get(Upload, upload_id)
            return bool(upload and upload.owner_id == owner_id and upload.kb_excluded)

        return await in_session(self._engine, work)
