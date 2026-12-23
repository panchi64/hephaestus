"""Telling clients that the thread list changed, so they re-read it instead of polling.

A tick says only when. Its timing alone would still tell a caller who can't see the Private
area that something private is at work, so there are two audiences, each with a feed, a
coalescing window and a version of its own, and nothing about a private thread reaches the
ordinary one: not a tick, not a delay, not a place in a subscriber's queue.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Callable, Collection
from contextlib import aclosing

from core.broadcast import SUBSCRIBER_QUEUE_MAX, Broadcast
from services.conversations import ListedChange

#: The least time between two ticks to one audience.
COALESCE_S = 0.25


class _Audience:
    """The first touch after a quiet spell publishes at once, and those within the window after
    it share one publish at its end."""

    def __init__(self, coalesce_s: float, queue_max: int) -> None:
        #: Versions, and None to have each subscriber check whether it still belongs here.
        self.feed: Broadcast[int | None] = Broadcast(queue_max=queue_max)
        self._coalesce_s: float = coalesce_s
        self._timer: asyncio.TimerHandle | None = None
        self._owed: bool = False
        # The time of the tick rather than a count, which would jump by the ticks withheld.
        self.version: int = _now_ms()

    def touch(self) -> None:
        if self.feed.closed:
            return
        if self._timer is not None:
            self._owed = True
            return
        self._tick()

    def subscribe(self) -> AsyncGenerator[int | None]:
        return self.feed.subscribe(lambda: (self.version,))

    def stop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self.feed.close()

    def _tick(self) -> None:
        self._owed = False
        self.version = max(self.version + 1, _now_ms())
        self._timer = asyncio.get_running_loop().call_later(self._coalesce_s, self._elapsed)
        self.feed.publish(self.version)

    def _elapsed(self) -> None:
        self._timer = None
        if self._owed:
            self._tick()


class ThreadListSignal:
    def __init__(
        self, *, coalesce_s: float = COALESCE_S, queue_max: int = SUBSCRIBER_QUEUE_MAX
    ) -> None:
        self._ordinary: _Audience = _Audience(coalesce_s, queue_max)
        self._all: _Audience = _Audience(coalesce_s, queue_max)
        # Threads known to be outside the Private area. One missing here is taken for private.
        self._ordinary_threads: set[str] = set()

    @property
    def subscriber_count(self) -> int:
        return self._ordinary.feed.subscriber_count + self._all.feed.subscriber_count

    def file(self, threads: Collection[str], private: bool) -> None:
        """Note which side of the Private area these threads are on."""
        if private:
            self._ordinary_threads.difference_update(threads)
        else:
            self._ordinary_threads.update(threads)

    def touch(self, threads: Collection[str]) -> None:
        """What the list shows of ``threads`` changed. Callers who can't see the Private area
        hear of it only when one of them is known to be ordinary."""
        if not self._ordinary_threads.isdisjoint(threads):
            self._ordinary.touch()
        self._all.touch()

    def touch_everyone(self) -> None:
        """The list changed in a way that has nothing to do with any one thread."""
        self._ordinary.touch()
        self._all.touch()

    def recheck_visibility(self) -> None:
        """The Private area opened or closed. Only the callers it changed anything for hear."""
        self._ordinary.feed.publish(None)
        self._all.feed.publish(None)

    def conversation_changed(self, change: ListedChange) -> None:
        if change.kind == "created":
            self.file(change.threads, change.private)
        self.touch(change.threads)
        if change.kind == "deleted":
            # A backup can bring the thread back as a private one.
            self._ordinary_threads.difference_update(change.threads)

    async def subscribe(self, sees_private: Callable[[], bool]) -> AsyncGenerator[int]:
        """The list's version for this caller's audience, then that of each change to it.

        ``sees_private`` is asked again before each delivery. A caller whose answer changed is
        moved to the other audience and given its version, since the list it sees changed."""
        while True:
            seen = sees_private()
            audience = self._all if seen else self._ordinary
            async with aclosing(audience.subscribe()) as versions:
                async for version in versions:
                    if sees_private() != seen:
                        break
                    if version is not None:
                        yield version
                else:
                    return

    def disconnect(self) -> None:
        self._ordinary.feed.disconnect()
        self._all.feed.disconnect()

    def stop(self) -> None:
        self._ordinary.stop()
        self._all.stop()


def _now_ms() -> int:
    return time.time_ns() // 1_000_000
