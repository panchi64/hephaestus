"""Fanning one stream of items out to subscribers that read at their own pace."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable, Iterable
from enum import Enum
from typing import Final

from core.shutdown import STOPPED, get_unless_shutdown

#: How far a subscriber may fall behind before it is dropped.
SUBSCRIBER_QUEUE_MAX = 1024


class _End(Enum):
    END = "END"


_END: Final = _End.END


class Broadcast[T]:
    """Hands each published item to every subscriber through a bounded queue of its own.

    A subscriber that falls ``queue_max`` items behind is dropped: its iteration ends, and
    it is the owner's backlog that lets it reconnect and catch up. The owner keeps that
    backlog, since what is worth replaying differs from one stream to the next.

    An owner that exposes :meth:`subscribe` returns its generator as it is. Yielding from
    it in a generator of the owner's own would put off the detach until that one is
    collected.
    """

    def __init__(self, *, queue_max: int = SUBSCRIBER_QUEUE_MAX) -> None:
        self._queue_max: int = queue_max
        self._subscribers: set[asyncio.Queue[T | _End]] = set()
        self._closed: bool = False
        self._disconnects: int = 0

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(self, item: T) -> None:
        """Synchronous, so a publish and the state it reports can't be seen apart."""
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                self._drop(queue)

    def close(self) -> None:
        """End every subscription, now and from here on. What a full queue held is lost."""
        if self._closed:
            return
        self._closed = True
        self._end_all()

    def disconnect(self) -> None:
        """End every subscription there is now, and stay open.

        Nothing unread is delivered afterwards, the rest of a backlog being replayed
        included.
        """
        self._disconnects += 1
        for queue in list(self._subscribers):
            self._drop(queue)

    async def subscribe(
        self,
        backlog: Callable[[], Iterable[T]] = tuple,
        *,
        on_attach: Callable[[], None] | None = None,
        on_detach: Callable[[], None] | None = None,
    ) -> AsyncGenerator[T]:
        """Yield what ``backlog()`` returns, then each item published from then on.

        ``backlog`` is read with the subscription already in place and no ``await`` in
        between, so an item is in one or the other and never in both or neither. Ends when
        the broadcast closes, the subscriber is dropped, or the app begins shutting down;
        a closed broadcast replays the backlog and stops.
        """
        queue: asyncio.Queue[T | _End] = asyncio.Queue(maxsize=self._queue_max)
        attached = False
        try:
            self._subscribers.add(queue)
            if on_attach is not None:
                on_attach()
            attached = True
            missed = list(backlog())
            already_closed = self._closed
            disconnects = self._disconnects
            for item in missed:
                yield item
                if self._disconnects != disconnects:
                    return
            if already_closed:
                return
            while True:
                item = await get_unless_shutdown(queue)
                if item is _END or item is STOPPED or self._disconnects != disconnects:
                    return
                yield item
        finally:
            self._subscribers.discard(queue)
            if attached and on_detach is not None:
                on_detach()

    def _end_all(self) -> None:
        for queue in list(self._subscribers):
            if queue.full():
                self._drop(queue)
            else:
                queue.put_nowait(_END)

    def _drop(self, queue: asyncio.Queue[T | _End]) -> None:
        self._subscribers.discard(queue)
        while not queue.empty():  # make room for the end marker
            _ = queue.get_nowait()
        queue.put_nowait(_END)
