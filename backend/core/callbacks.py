"""Listeners one owner tells of a change, none of which can keep the rest from hearing."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterator

logger = logging.getLogger(__name__)


class Callbacks[*Args]:
    """Synchronous listeners, called in the order they were added.

    One that raises is logged under ``what`` and the rest are still called: the change it
    was told of has already happened, so nothing is left to undo. ``describe`` turns what
    was fired into the detail the log line names (a run id, a machine key).

    With ``reraise`` the first failure is raised once every listener has been called, for
    an owner whose caller must not take the change for complete when a listener enforcing
    it failed.
    """

    def __init__(
        self,
        what: str,
        *,
        describe: Callable[[*Args], str] | None = None,
        level: int = logging.ERROR,
        reraise: bool = False,
    ) -> None:
        self._what: str = what
        self._describe: Callable[[*Args], str] | None = describe
        self._level: int = level
        self._reraise: bool = reraise
        self._callbacks: list[Callable[[*Args], None]] = []

    def add(self, callback: Callable[[*Args], None]) -> None:
        self._callbacks.append(callback)

    def fire(self, *args: *Args) -> None:
        self._call(list(self._callbacks), *args)

    def fire_once(self, *args: *Args) -> None:
        """Call each listener and forget it. One added meanwhile waits for the next fire."""
        owed, self._callbacks = self._callbacks, []
        self._call(owed, *args)

    def clear(self) -> None:
        self._callbacks.clear()

    def __len__(self) -> int:
        return len(self._callbacks)

    def __iter__(self) -> Iterator[Callable[[*Args], None]]:
        return iter(list(self._callbacks))

    def _call(self, callbacks: list[Callable[[*Args], None]], *args: *Args) -> None:
        first: Exception | None = None
        for callback in callbacks:
            try:
                callback(*args)
            except Exception as exc:
                detail = f" for {self._describe(*args)}" if self._describe is not None else ""
                logger.log(
                    self._level, "%s: a listener failed%s", self._what, detail, exc_info=True
                )
                first = first or exc
        if first is not None and self._reraise:
            raise first


class AsyncCallbacks[*Args]:
    """Awaited listeners, each finished before the next starts, isolated and logged as
    :class:`Callbacks` does its own. A cancellation passes through."""

    def __init__(self, what: str, *, describe: Callable[[*Args], str] | None = None) -> None:
        self._what: str = what
        self._describe: Callable[[*Args], str] | None = describe
        self._callbacks: list[Callable[[*Args], Awaitable[object]]] = []

    def add(self, callback: Callable[[*Args], Awaitable[object]]) -> None:
        self._callbacks.append(callback)

    async def fire(self, *args: *Args) -> None:
        for callback in list(self._callbacks):
            try:
                _ = await callback(*args)
            except Exception:
                detail = f" for {self._describe(*args)}" if self._describe is not None else ""
                logger.exception("%s: a listener failed%s", self._what, detail)

    def clear(self) -> None:
        self._callbacks.clear()

    def __len__(self) -> int:
        return len(self._callbacks)

    def __iter__(self) -> Iterator[Callable[[*Args], Awaitable[object]]]:
        return iter(list(self._callbacks))
