"""One lock per key, kept only while somebody holds or waits for it."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from weakref import WeakValueDictionary


class KeyedLocks[K]:
    """Serialises work per key without the table of locks growing with the keys seen.

    A lock is referenced by whoever holds it and by each waiter, and by nothing else, so
    its entry goes as soon as it is idle. The lock is never handed out: a caller that held
    only the key could find a different lock under it by the time it came to acquire.
    """

    def __init__(self) -> None:
        self._locks: WeakValueDictionary[K, asyncio.Lock] = WeakValueDictionary()

    @asynccontextmanager
    async def holding(self, key: K) -> AsyncGenerator[None]:
        """Run the block while nothing else holds ``key``."""
        lock = self._locks.get(key)
        if lock is None:
            lock = self._locks[key] = asyncio.Lock()
        async with lock:
            yield

    def locked(self, key: K) -> bool:
        lock = self._locks.get(key)
        return lock is not None and lock.locked()

    def __len__(self) -> int:
        """At most how many keys are held or waited for: a waiter that was cancelled keeps
        its key until its task is collected."""
        return len(self._locks)
