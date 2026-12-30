"""A time limit on model work that doesn't count time spent waiting in line.

A plain timeout around a model call also measures the queue in front of the endpoint
(`runs/endpoint_gate.py`), so a healthy request behind a long turn would fail without
having been sent.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar


class _Budget:
    """One limit's remaining seconds, held while any request under it is in line."""

    def __init__(self, scope: asyncio.Timeout) -> None:
        self._scope: asyncio.Timeout = scope
        self._waiting: int = 0
        self._left: float = 0.0
        #: Its block has ended, though a task started in it may go on.
        self.over: bool = False

    def hold(self) -> None:
        self._waiting += 1
        deadline = self._scope.when()
        if self.over or self._scope.expired():
            return
        if self._waiting == 1 and deadline is not None:
            self._left = deadline - asyncio.get_running_loop().time()
            self._scope.reschedule(None)

    def release(self) -> None:
        self._waiting -= 1
        if self.over or self._scope.expired():
            return
        if self._waiting == 0 and self._scope.when() is None:
            self._scope.reschedule(asyncio.get_running_loop().time() + self._left)


_BUDGETS: ContextVar[tuple[_Budget, ...]] = ContextVar("served_timeout_budgets", default=())


@asynccontextmanager
async def served_timeout(seconds: float | None) -> AsyncGenerator[asyncio.Timeout | None]:
    """``asyncio.timeout`` that runs only while no request inside it is in line. ``None`` or
    zero is no limit. Yields the timeout, for asking whether it was the one that expired.

    Raises:
        TimeoutError: The work took longer than ``seconds``, waiting in line left out.
    """
    if not seconds:
        yield None
        return
    async with asyncio.timeout(seconds) as scope:
        budget = _Budget(scope)
        token = _BUDGETS.set((*_BUDGETS.get(), budget))
        try:
            yield scope
        finally:
            budget.over = True
            _BUDGETS.reset(token)


@contextmanager
def in_line() -> Generator[None]:
    """Hold every enclosing :func:`served_timeout` while a request waits for its place."""
    budgets = _BUDGETS.get()
    for budget in budgets:
        budget.hold()
    try:
        yield
    finally:
        for budget in budgets:
            budget.release()
