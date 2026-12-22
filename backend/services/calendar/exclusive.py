"""One writer at a time per calendar, whose work isn't cut off halfway.

A sync reads its server's list, then writes here and there by it. A deletion or an edit in
between would be undone by what the sync read before it.

The one interruption is the workspace closing: `ExclusiveWrites.drain` waits for what runs, but
not for as long as a server may take. So work must do every step a server can't take back only
once the local record would survive stopping there.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine, Iterable
from weakref import WeakValueDictionary

from core.tasks import STOP_TIMEOUT_S, cancel_and_wait
from services.calendar.dav import DavError, OutcomeUnknown

logger = logging.getLogger(__name__)

# How long a request waits for a sync or another change before it gives up.
WAIT_S = 5.0


class CalendarBusy(DavError):
    """The change wasn't started: the calendar wasn't free within `WAIT_S`, or the workspace
    is closing."""


class ExclusiveWrites:
    """The changes and syncs running on one open workspace's calendars."""

    def __init__(self) -> None:
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        # The loop alone holds a task only weakly, and an abandoned one has no other holder.
        self._running: set[asyncio.Task[object]] = set()
        self._closed: bool = False

    async def run[T](
        self, calendar_ids: Iterable[str], work: Callable[[], Coroutine[object, object, T]]
    ) -> T:
        """Run ``work`` while nothing else writes to these calendars.

        Raises `CalendarBusy` when they aren't free in time or the workspace is closing, and
        `OutcomeUnknown` when it closed before ``work`` was done. A caller that is cancelled
        while it waits leaves nothing done. Cancelled later, it stops waiting for ``work``,
        which finishes: what a server was told can't be taken back.
        """
        held = await self._acquire(calendar_ids)
        if self._closed:
            _release(held)
            raise CalendarBusy("Hephaestus is being locked; unlock it, then try again")
        task = asyncio.ensure_future(work())
        self._running.add(task)
        task.add_done_callback(self._running.discard)
        task.add_done_callback(lambda _: _release(held))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            caller = asyncio.current_task()
            if task.cancelled() and not (caller and caller.cancelling()):
                raise OutcomeUnknown(
                    "Hephaestus was locked before the calendar's server was done, so it isn't "
                    + "known what changed there; unlock it and sync to find out"
                ) from None
            task.add_done_callback(_log_failure)
            raise

    async def drain(self, timeout_s: float) -> None:
        """Start nothing more, and wait up to ``timeout_s`` for what runs. What is still
        running then is cancelled, so that nothing reads the store after it closes."""
        self._closed = True
        if not self._running:
            return
        _, late = await asyncio.wait(set(self._running), timeout=timeout_s)
        if late:
            logger.warning("calendar: %d changes were cut off by the workspace closing", len(late))
        _ = await asyncio.gather(*(cancel_and_wait(task, STOP_TIMEOUT_S) for task in late))

    async def _acquire(self, calendar_ids: Iterable[str]) -> list[asyncio.Lock]:
        held: list[asyncio.Lock] = []
        try:
            async with asyncio.timeout(WAIT_S):
                # Always in one order, so two moves between the same calendars can't deadlock.
                for calendar_id in sorted(set(calendar_ids)):
                    lock = self._locks.setdefault(calendar_id, asyncio.Lock())
                    _ = await lock.acquire()
                    held.append(lock)
        except TimeoutError:
            _release(held)
            raise CalendarBusy(
                "the calendar is busy with a sync or another change; try again in a moment"
            ) from None
        except asyncio.CancelledError:
            _release(held)
            raise
        return held


def _release(locks: list[asyncio.Lock]) -> None:
    while locks:
        locks.pop().release()


def _log_failure[T](task: asyncio.Task[T]) -> None:
    """Say how abandoned work ended, since nobody is left to hear it."""
    if not task.cancelled() and (failure := task.exception()) is not None:
        logger.warning("calendar: a change failed after its request ended: %s", type(failure))
