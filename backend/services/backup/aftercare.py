"""What an import leaves to be rebuilt here: vectors, the search index, unfinished extractions,
and who a private file belongs to."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import batched

from models.conversation import Conversation
from models.memory import Memory
from models.upload import Upload, UploadStatus
from services.conversations import ConversationStore
from services.corpus.uploads import UploadsAdapter
from services.private_uploads import UploadPrivacy
from services.reindex import EmbeddingReindexer
from services.uploads import UploadStore

from .report import BackupImportReport

#: Threads named in one query.
_THREADS_AT_ONCE = 500


@dataclass(frozen=True)
class ImportAftercare:
    conversations: ConversationStore
    uploads: UploadStore
    upload_index: UploadsAdapter
    upload_privacy: UploadPrivacy
    reindexer: EmbeddingReindexer

    async def settle(self, owner_id: str, report: BackupImportReport) -> None:
        """Bring the rest of the app up to the rows ``report`` says were written."""
        threads = report.written.get(Conversation.__name__, [])
        uploads = report.written.get(Upload.__name__, [])
        await self._announce_private(owner_id, set(threads))
        for some in batched(threads, _THREADS_AT_ONCE, strict=False):
            await self.upload_privacy.reconcile_conversations(owner_id, some)
        for upload_id in uploads:
            view = await self.uploads.get(owner_id, upload_id)
            if view.status == UploadStatus.QUEUED:
                _ = await self.uploads.retry(owner_id, upload_id)
            elif view.extracted_text:
                self.upload_index.index_upload(owner_id, upload_id, view.extracted_text)
        if threads or report.written.get(Memory.__name__):
            self.reindexer.trigger(owner_id)

    async def _announce_private(self, owner_id: str, threads: set[str]) -> None:
        """File the private threads again, so whatever keeps their session folders apart
        hears of them."""
        waiting = threads & await self.conversations.private_ids(owner_id)
        while waiting:
            waiting -= await self.conversations.set_private(waiting.pop(), True)
