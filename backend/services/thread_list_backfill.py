"""Fills the thread list's columns on rows that lack them, after unlock: a migration can add the
columns, but has no key to seal a preview with."""

from __future__ import annotations

import asyncio
import contextlib

from core.tasks import TaskSet
from core.vault import VaultLocked
from runs import RunRegistry
from services.conversations import ConversationStore

#: Threads filled in one transaction, which holds SQLite's only writer.
_BATCH = 20
#: How often a pass held back by a run checks whether it has ended.
_BUSY_POLL_S = 1.0


class ThreadListBackfill:
    """One pass per unlock over the rows left to fill. Whatever it doesn't reach, the next
    unlock's pass does, and until then the list works those rows out as it reads them."""

    def __init__(self, store: ConversationStore, runs: RunRegistry, owner_id: str) -> None:
        self._store: ConversationStore = store
        self._runs: RunRegistry = runs
        self._owner_id: str = owner_id
        self._tasks: TaskSet = TaskSet("thread list backfill")
        self._stopping: asyncio.Event = asyncio.Event()
        #: Set once this unlock's pass has ended, however it ended.
        self.finished: asyncio.Event = asyncio.Event()

    async def start(self) -> None:
        self._stopping.clear()
        self.finished.clear()
        _ = self._tasks.spawn(self._pass(), name="thread-list-backfill")

    async def _pass(self) -> None:
        try:
            await self.run()
        finally:
            self.finished.set()

    async def stop(self) -> None:
        self._stopping.set()
        await self._tasks.stop()

    async def run(self) -> None:
        """Fill every row that lacks the columns, visiting each once: one whose newest message
        can't be opened stays unfilled."""
        after = ""
        while await self._may_continue():
            unfilled = await self._store.unfilled_ids(after=after, limit=_BATCH)
            if not unfilled:
                return
            try:
                await self._store.fill_unfilled(unfilled)
            except VaultLocked:
                return
            after = unfilled[-1]

    async def _may_continue(self) -> bool:
        """Wait out the operator's runs. False once stopping or locked."""
        while self._open() and self._runs.working(self._owner_id):
            with contextlib.suppress(TimeoutError):
                _ = await asyncio.wait_for(self._stopping.wait(), _BUSY_POLL_S)
        return self._open()

    def _open(self) -> bool:
        return self._store.vault.is_unlocked and not self._stopping.is_set()
