"""Which uploads belong to the Private area.

A file is private while every chat that attaches it is private. Uploads are deduplicated
per account, so a file sent in an ordinary chat becomes ordinary. A file no chat attaches
keeps the flag it has, so one staged in a private composer stays private until a recorded
send says otherwise, and one whose only private message was removed stays private.

The flags follow recorded messages. The store names the files of every message it records,
and they are settled in the background, since a stopped turn records its prompt where
nothing can wait. A turn settles its own files before the model is called, and locking the
Private area settles whatever is left first. Filing, deleting and teardown settle the files
they touch.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Iterable

from core.tasks import STOP_TIMEOUT_S, cancel_and_wait
from services.conversations import ConversationStore
from services.uploads import UploadStore

logger = logging.getLogger(__name__)


class UploadPrivacy:
    def __init__(self, uploads: UploadStore, conversations: ConversationStore) -> None:
        self._uploads: UploadStore = uploads
        self._conversations: ConversationStore = conversations
        #: Recorded with a message and not settled yet, by thread. One that failed stays due.
        self._due: dict[str, set[str]] = {}
        self._settling: asyncio.Lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        conversations.on_attached(self._attached)

    async def stop(self) -> None:
        await cancel_and_wait(self._task, STOP_TIMEOUT_S)

    async def reconcile(self, owner_id: str, upload_ids: Iterable[str]) -> None:
        """Recompute these uploads' Private flags from the chats that attach them."""
        privacy = await self._conversations.attachment_privacy(owner_id, upload_ids)
        await self._uploads.set_private(
            owner_id, {uid: flag for uid, flag in privacy.items() if flag is not None}
        )

    async def reconcile_conversations(self, owner_id: str, conversation_ids: Iterable[str]) -> None:
        """Recompute the flags of every upload attached in these conversations."""
        ids = await self._conversations.attachment_ids(owner_id, conversation_ids)
        await self.reconcile(owner_id, ids)

    async def settle(self, conversation_id: str) -> None:
        """Settle the files this thread's messages were recorded with. Raises what stopped
        it, and they stay due."""
        async with self._settling:
            while due := frozenset(self._due.get(conversation_id, ())):
                owner_id = await self._conversations.owner_of(conversation_id)
                if owner_id is not None:
                    await self.reconcile(owner_id, due)
                self._due[conversation_id] -= due
            _ = self._due.pop(conversation_id, None)

    async def settle_doomed(
        self, owner_id: str, conversation_ids: Iterable[str], private: Collection[str]
    ) -> None:
        """Settle the files of threads about to be deleted, while they still say whose files
        they are: a file no thread attaches keeps the flag it has. When that fails, every file
        of a thread in ``private`` is made private, for :meth:`reconcile` to correct after the
        delete. Raises only when that fails too."""
        for conversation_id in conversation_ids:
            try:
                await self.settle(conversation_id)
            except Exception:
                logger.exception("uploads: could not settle the files of %s", conversation_id)
                if conversation_id in private:
                    ids = await self._conversations.attachment_ids(owner_id, [conversation_id])
                    async with self._settling:
                        await self._uploads.set_private(owner_id, dict.fromkeys(ids, True))

    async def settle_all(self) -> set[str]:
        """Settle every thread's. One that fails is logged and stays due. Returns those."""
        failed: set[str] = set()
        for conversation_id in list(self._due):
            try:
                await self.settle(conversation_id)
            except Exception:
                failed.add(conversation_id)
                logger.exception("uploads: could not settle the files of %s", conversation_id)
        return failed

    async def settle_private_threads(self, owner_id: str) -> None:
        """Settle the files of every private thread, for a process that ended between
        recording a message and settling its files."""
        if threads := await self._conversations.private_ids(owner_id):
            await self.reconcile_conversations(owner_id, threads)

    def _attached(self, conversation_id: str, upload_ids: set[str]) -> None:
        self._due.setdefault(conversation_id, set()).update(upload_ids)
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(
                self._settle_soon(), name="upload-privacy"
            )

    async def _settle_soon(self) -> None:
        failed: set[str] = set()
        while self._due.keys() - failed:
            failed = await self.settle_all()
