"""Per-domain politeness — space out requests to one site.

A burst of requests at one host trips its rate limiter, and hammering a site in parallel
reads as bot-like. This serializes same-host requests in arrival order with a minimum gap
between them, while different hosts run concurrently. Web fetch keys it by the page's host;
web search keys it by the SearXNG instance, whose every query fans out to the same engines
from one IP. Keyed by hostname — no public-suffix list, and subdomains throttle
independently.

In-memory and per-process. ``min_interval_s <= 0`` makes ``slot`` a no-op.
"""

from __future__ import annotations

import asyncio
import time
import urllib.parse
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import ClassVar, final

_MAX_TRACKED = 4096  # bound the per-host bookkeeping in a long-running process


@final
class _Slot:
    """One host's politeness state: its serialization lock and the last-finish time."""

    __slots__: ClassVar[tuple[str, ...]] = ("lock", "last")

    def __init__(self) -> None:
        self.lock: asyncio.Lock = asyncio.Lock()
        self.last: float = 0.0


class DomainThrottle:
    """Enforce a minimum interval between requests to the same host.

    Holding the per-host lock across the request both spaces requests out and prevents
    same-host requests from running in parallel; other hosts are unaffected."""

    def __init__(self, *, min_interval_s: float) -> None:
        self._min_interval_s: float = min_interval_s
        self._slots: dict[str, _Slot] = {}  # host -> its lock + last-finish time

    def tracks(self, host: str) -> bool:
        """Whether ``host`` still has a slot in the pruned table."""
        return host in self._slots

    @asynccontextmanager
    async def slot(self, url: str, *, wait_s: float | None = None) -> AsyncGenerator[None]:
        """Acquire this host's slot: wait for earlier same-host requests, then for any
        remaining gap since the last one finished, then run. Raises :class:`TimeoutError`
        when the slot isn't free within ``wait_s`` seconds."""
        if self._min_interval_s <= 0:
            yield
            return
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not host:
            yield
            return
        slot = self._slots.get(host)
        if slot is None:
            if len(self._slots) >= _MAX_TRACKED:
                # Prune only idle hosts — never drop a slot whose lock is held, or two
                # same-host requests would acquire different locks and run in parallel.
                for h in [h for h, s in self._slots.items() if not s.lock.locked()]:
                    del self._slots[h]
            slot = self._slots.setdefault(host, _Slot())
        deadline = None if wait_s is None else asyncio.get_running_loop().time() + wait_s
        async with asyncio.timeout_at(deadline):
            _ = await slot.lock.acquire()
        try:
            async with asyncio.timeout_at(deadline):
                wait = self._min_interval_s - (time.monotonic() - slot.last)
                if wait > 0:
                    await asyncio.sleep(wait)
            try:
                yield
            finally:
                slot.last = time.monotonic()
        finally:
            slot.lock.release()
