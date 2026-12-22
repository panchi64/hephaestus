"""One writer at a time per calendar, whose work isn't cut off halfway.

A sync reads its server's list, then writes here and there by it. A deletion or an edit in
between would be undone by what the sync read before it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine, Iterable
from weakref import WeakValueDictionary

from services.calendar.dav import DavError

logger = logging.getLogger(__name__)

# How long a request waits for a sync or another change before it gives up.
WAIT_S = 5.0

# Module-level, because each request builds its own `CalDavSync`.
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
# The loop alone holds a task only weakly, and an abandoned one has no other holder.
_running: set[object] = set()


class CalendarBusy(DavError):
    """Another change to the calendar, or a sync, was still running after `WAIT_S`."""


async def exclusively[T](
    calendar_ids: Iterable[str], work: Callable[[], Coroutine[object, object, T]]
) -> T:
    """Run ``work`` while nothing else writes to these calendars.

    Raises `CalendarBusy` when they aren't free in time. A caller that is cancelled while it
    waits leaves nothing done. Cancelled later, it stops waiting for ``work``, which finishes:
    what a server was told can't be taken back.
    """
    held: list[asyncio.Lock] = []
    try:
        async with asyncio.timeout(WAIT_S):
            # Always in one order, so two moves between the same calendars can't deadlock.
            for calendar_id in sorted(set(calendar_ids)):
                lock = _locks.setdefault(calendar_id, asyncio.Lock())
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

    task = asyncio.ensure_future(work())
    _running.add(task)
    task.add_done_callback(_running.discard)
    task.add_done_callback(lambda _: _release(held))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        task.add_done_callback(_log_failure)
        raise


def _release(locks: list[asyncio.Lock]) -> None:
    while locks:
        locks.pop().release()


def _log_failure[T](task: asyncio.Task[T]) -> None:
    """Say how abandoned work ended, since nobody is left to hear it."""
    if not task.cancelled() and (failure := task.exception()) is not None:
        logger.warning("calendar: a change failed after its request ended: %s", type(failure))
