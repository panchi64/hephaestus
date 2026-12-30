"""How many runs a model server serves at once, and who waits for it.

A local server with one slot serves one request at a time whatever the app does; without a
gate the rest queue invisibly inside the server, in arrival order, while each one evicts
the prompt cache the last one built. The gate moves that queue into the app, where it has
an order and a position the operator can see.

**A run leases its primary endpoint for its whole turn**, not per request, and gives the
place up between requests when something needs it more (`runs/endpoint_line.py`).

**Requests outside a lease wait their turn one at a time** (titles, summaries, the
reviewer, a fold). A request made from inside a run that already holds that server passes
straight through: the run's own utility call must not wait for the run's own lease.

**Order is by lane, then arrival**: the operator's own turns and routine runs, then threads
the agents opened for themselves, then other unattended work. A saturated endpoint queues;
it never falls through to a fallback endpoint, because a fallback chain is for failures,
not for load.

**A run that waits for a server holds no other.** One that needs a second, full server gives
its first place up for the wait, so two runs can't wait on each other.
"""

from __future__ import annotations

import itertools
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import Context, ContextVar, copy_context
from dataclasses import dataclass

from .endpoint_line import Line
from .endpoint_place import Endpoint, Place, WaitListener
from .governor import Governor
from .lanes import Lane, lane_for

__all__ = [
    "Endpoint",
    "EndpointGate",
    "WaitListener",
    "lacks_place",
    "outside_lease",
    "take_place_back",
]

_RANK: dict[Lane, int] = {"interactive": 0, "routine": 0, "linked": 1, "background": 2}


@dataclass(frozen=True)
class _Lease:
    line: Line
    place: Place


_LEASE: ContextVar[_Lease | None] = ContextVar("endpoint_lease", default=None)


def _live_lease() -> _Lease | None:
    """The current run's lease, unless it is over."""
    lease = _LEASE.get()
    return lease if lease is not None and not lease.place.closed else None


def outside_lease() -> Context:
    """A copy of the current context whose requests take a place of their own, at the
    rank of the lease held here. For a task that may outlive that lease: passing through
    it would leave a request on the endpoint after the lease is handed to the next run."""
    context = copy_context()
    lease = context.get(_LEASE)
    if lease is not None:
        _ = context.run(_LEASE.set, _Lease(lease.line, lease.place.outside()))
    return context


def lacks_place() -> bool:
    """Whether the current run gave its place up and must take it back to go on."""
    lease = _live_lease()
    return lease is not None and not lease.place.held


async def take_place_back() -> None:
    """Wait for the current run's place if it gave it up."""
    if lease := _live_lease():
        await lease.line.take_back(lease.place)


class EndpointGate:
    """``governor`` decides how many requests a server should have now. The slot count the
    server reports bounds it."""

    def __init__(self, governor: Governor | None = None) -> None:
        self._governor: Governor = governor or Governor()
        self._governor.attach(self)
        self._lines: dict[str, Line] = {}
        self._leases: dict[str, _Lease] = {}
        self._seq: itertools.count[int] = itertools.count()

    @property
    def governor(self) -> Governor:
        return self._governor

    def snapshot(self, key: str) -> tuple[int, int]:
        """Running and waiting counts for one line (:attr:`Endpoint.key`)."""
        line = self._lines.get(key)
        return (line.held, line.waiting) if line else (0, 0)

    def settle(self, key: str) -> None:
        """Act on a level that changed for one line."""
        if line := self._lines.get(key):
            line.settle()

    def waits(self, run_id: str) -> bool:
        """Whether a run is in line for its place."""
        lease = self._leases.get(run_id)
        return lease is not None and lease.place.granted is not None

    def make_room(self, run_id: str) -> bool:
        """Have unattended work step aside for a waiting run, once its current request ends.
        False when the run isn't waiting or nothing can step aside."""
        if not self.waits(run_id):
            return False
        lease = self._leases[run_id]
        return lease.line.make_room(lease.place)

    def promote(self, run_id: str) -> None:
        """Treat a run as the operator's own from here on."""
        if lease := self._leases.get(run_id):
            lease.line.promote(lease.place, _RANK["interactive"])

    @asynccontextmanager
    async def lease(
        self,
        endpoint: Endpoint | None,
        kind: str,
        *,
        run_id: str = "",
        attended: bool = False,
        listener: WaitListener | None = None,
    ) -> AsyncGenerator[None]:
        """Hold a place on ``endpoint`` for the block, waiting in line for it first. Requests
        made inside the block (and in tasks it starts) to the same server pass through.

        Args:
            endpoint: What to lease; None leases nothing.
            kind: The run's kind, which decides its lane and so its rank.
            run_id: What :meth:`make_room` and :meth:`promote` know the lease by.
            attended: Rank the run as the operator's own whatever its kind.
            listener: Hears the run's position while it waits.
        """
        if endpoint is None:
            yield
            return
        lane: Lane = "interactive" if attended else lane_for(kind)
        line = self._line(endpoint)
        place = Place(
            endpoint=endpoint,
            rank=_RANK[lane],
            seq=next(self._seq),
            yields=lane != "interactive",
            listener=listener,
        )
        lease = _Lease(line, place)
        if run_id:
            self._leases[run_id] = lease
        try:
            await line.take(place)
            place.told = None
            token = _LEASE.set(lease)
            try:
                yield
            finally:
                place.closed = True
                _LEASE.reset(token)
                line.drop(place)
        finally:
            _ = self._leases.pop(run_id, None)

    @asynccontextmanager
    async def request(self, endpoint: Endpoint) -> AsyncGenerator[Place]:
        """Hold one place on ``endpoint`` for one model request, and yield it. The block may
        be exited on another task than the one that entered it, as a streamed response is."""
        line = self._line(endpoint)
        own = _live_lease()
        if own is not None and own.line is line:
            await line.open(own.place)
            try:
                yield own.place
            finally:
                line.close(own.place)
            return
        started_by = _LEASE.get()
        place = Place(
            endpoint=endpoint,
            rank=started_by.place.rank if started_by is not None else _RANK["background"],
            seq=next(self._seq),
            one_off=True,
        )
        if own is not None and not line.fits(place):
            own.line.step_aside(own.place)
        await line.take(place)
        try:
            yield place
        finally:
            line.drop(place)

    def _line(self, endpoint: Endpoint) -> Line:
        return self._lines.setdefault(endpoint.key, Line(self._governor.level))
