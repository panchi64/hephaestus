"""Keeping a background task alive, and stopping one without trusting it to stop.

A cancelled task is assumed to get out of the way promptly, but one that catches
``CancelledError`` and carries on, or sits in a cleanup that itself blocks, turns
``await task`` into a shutdown that never ends. :func:`cancel_and_wait` bounds that wait.
:class:`TaskSet` holds the tasks nothing awaits.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Collection, Coroutine, Iterator
from contextvars import Context

logger = logging.getLogger(__name__)

# The default patience for a task whose cancellation is expected to be instant — a loop
# parked on a sleep or a queue. Anything with real cleanup in its ``finally`` passes more.
STOP_TIMEOUT_S = 2.0


async def cancel_and_wait(task: asyncio.Task[object] | None, timeout: float) -> None:
    """Cancel ``task`` and wait up to ``timeout`` seconds for it to unwind.

    Returns once the task is done *or* the wait runs out — never raises for the task's own
    cancellation or a timeout, so a teardown loop can call it on every unit and carry on.
    A task that ignored the cancel is logged and abandoned (it is still cancelled; we just
    stop waiting). ``None`` and an already-finished task are no-ops. An exception the task
    itself ended with is not re-raised: a task being torn down has no caller left to hear it.
    """
    if task is None or task.done():
        return
    _ = task.cancel()
    # ``wait`` rather than ``wait_for``: it never cancels the task a second time and never
    # raises the task's result, which is exactly the contract above.
    done, _ = await asyncio.wait({task}, timeout=timeout)
    if not done:
        logger.warning(
            "task %s did not stop within %.1fs of being cancelled", task.get_name(), timeout
        )
        return
    with contextlib.suppress(asyncio.CancelledError, Exception):
        _ = task.exception()  # retrieve, so an error here never warns as never-retrieved


async def wait_all(tasks: Collection[asyncio.Task[object]]) -> None:
    """Wait until every task in ``tasks`` is done, including tasks added while waiting.

    Only unfinished tasks are awaited. A finished one leaves such a set through its done
    callback, which runs on a later turn of the loop, and gathering only finished tasks
    never yields to the loop: ``while tasks: await gather(*tasks)`` spins forever there.
    """
    while pending := [task for task in tasks if not task.done()]:
        _ = await asyncio.wait(pending)


class TaskSet:
    """Background tasks one owner started and nothing awaits.

    The loop holds a task only weakly, so one nobody keeps can be collected mid-flight;
    this keeps each until it is done. A task that ends in an exception is logged under
    ``name``, since no caller is left to hear it; ``log_failures`` is off for an owner whose
    callers do await the task.
    """

    def __init__(self, name: str, *, log_failures: bool = True) -> None:
        self._name: str = name
        self._log_failures: bool = log_failures
        self._tasks: set[asyncio.Task[object]] = set()

    def spawn[T](
        self,
        work: Coroutine[object, object, T],
        *,
        name: str | None = None,
        context: Context | None = None,
    ) -> asyncio.Task[T]:
        task = asyncio.create_task(work, name=name, context=context)
        self.adopt(task)
        return task

    def adopt(self, task: asyncio.Task[object]) -> None:
        """Keep a task started elsewhere."""
        self._tasks.add(task)
        task.add_done_callback(self._done)

    def __len__(self) -> int:
        return len(self._tasks)

    def __iter__(self) -> Iterator[asyncio.Task[object]]:
        return iter(list(self._tasks))

    async def wait(self, timeout: float | None = None) -> bool:
        """Until every task is done, those started meanwhile included, or ``timeout`` seconds
        pass. False when some were still running. Never from one of the set's own tasks,
        which would be waiting for itself."""
        try:
            async with asyncio.timeout(timeout):
                await wait_all(self._tasks)
        except TimeoutError:
            return False
        return True

    async def stop(self, timeout: float = STOP_TIMEOUT_S) -> None:
        """Give the tasks ``timeout`` seconds to finish, then cancel what is left, those
        started meanwhile included, and wait the same again for each round to unwind."""
        if await self.wait(timeout):
            return
        while late := self._unfinished():
            logger.warning("%s: cancelling %d task(s) still running at stop", self._name, len(late))
            for task in late:
                _ = task.cancel()
            _, stuck = await asyncio.wait(late, timeout=timeout)
            if stuck:
                logger.warning(
                    "%s: %d task(s) did not stop within %.1fs of being cancelled",
                    self._name,
                    len(stuck),
                    timeout,
                )
                return

    def cancel(self) -> None:
        """Cancel every task without waiting for any."""
        for task in list(self._tasks):
            _ = task.cancel()

    def _unfinished(self) -> list[asyncio.Task[object]]:
        return [task for task in self._tasks if not task.done()]

    def _done(self, task: asyncio.Task[object]) -> None:
        self._tasks.discard(task)
        if task.cancelled() or not self._log_failures:
            return
        failure = task.exception()
        if failure is not None:
            logger.error("%s: a background task failed", self._name, exc_info=failure)
