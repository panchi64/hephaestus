"""What an import leaves to be rebuilt here: vectors, the search index, unfinished
extractions, the thread list's count and preview, and which files the Private area holds. A
restored thread is in use as soon as its batch is written, so nothing here may touch what the
store holds of it."""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass
from itertools import batched

from models.conversation import Conversation
from models.memory import Memory
from models.upload import Upload, UploadStatus
from services.conversations import ConversationStore
from services.corpus.uploads import UploadsAdapter
from services.reindex import EmbeddingReindexer
from services.uploads import UploadStore

from .report import BackupImportReport

logger = logging.getLogger(__name__)

#: Ids named in one query.
_AT_ONCE = 500
#: Threads whose list columns are written in one transaction, which holds SQLite's only writer.
_FILLED_AT_ONCE = 20


@dataclass(frozen=True)
class ImportAftercare:
    conversations: ConversationStore
    uploads: UploadStore
    upload_index: UploadsAdapter
    reindexer: EmbeddingReindexer

    async def settle(self, owner_id: str, report: BackupImportReport) -> None:
        """Bring the rest of the app up to the rows ``report`` says were written, and add to
        it how many files here became private. An import that failed midway needs it too."""
        threads = report.written.get(Conversation.__name__, [])
        uploads = report.written.get(Upload.__name__, [])
        await self._announce_private(owner_id, set(threads))
        report.moved_to_private += await self._hide_private_files(owner_id, threads, uploads)
        for upload_id in uploads:
            try:
                await self._index(owner_id, upload_id)
            except Exception:  # one unreadable file mustn't keep the rest out of search
                logger.exception("backup: restored upload %s wasn't indexed", upload_id)
        if threads or report.written.get(Memory.__name__):
            self.reindexer.trigger(owner_id)
        try:
            for some in batched(threads, _FILLED_AT_ONCE, strict=False):
                await self.conversations.fill_unfilled(some)
        except Exception:  # the list works unfilled rows out as it reads them
            logger.exception("backup: restored threads' list columns weren't filled")

    async def _announce_private(self, owner_id: str, threads: set[str]) -> None:
        """File every restored thread again, so whatever keeps the session folders apart
        hears of them. An ordinary one may be a private thread deleted here and brought back."""
        waiting = threads & await self.conversations.private_ids(owner_id)
        self.conversations.refile(threads - waiting, False)
        while waiting:
            waiting -= await self.conversations.set_private(waiting.pop(), True)

    async def _hide_private_files(
        self, owner_id: str, threads: Collection[str], uploads: Collection[str]
    ) -> int:
        """Make private each file that only private threads use, among the restored ones and
        those the restored threads attach. Never the other way: an import opens nothing up."""
        attached = set(uploads)
        for some in batched(threads, _AT_ONCE, strict=False):
            attached |= await self.conversations.attachment_ids(owner_id, some)
        moved = 0
        for some in batched(sorted(attached), _AT_ONCE, strict=False):
            privacy = await self.conversations.attachment_privacy(owner_id, some)
            hidden = await self.uploads.owned_ids(owner_id, [i for i, p in privacy.items() if p])
            hidden -= await self.uploads.private_among(owner_id, list(hidden))
            await self.uploads.set_private(owner_id, dict.fromkeys(hidden, True))
            moved += len(hidden)
        return moved

    async def _index(self, owner_id: str, upload_id: str) -> None:
        view = await self.uploads.get(owner_id, upload_id)
        if view.status == UploadStatus.QUEUED:
            _ = await self.uploads.retry(owner_id, upload_id)
        elif view.extracted_text:
            self.upload_index.index_upload(owner_id, upload_id, view.extracted_text)
