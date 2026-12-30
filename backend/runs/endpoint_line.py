"""One model server's line: who has a place on it, who waits, and who steps aside.

A **place** is one unit of the server's level. A run takes one for its whole turn, because
another run's request between two of its own costs it the server's prompt cache, but it can
give the place up between requests and take it back before its next one. A **one-off**
request (a title, a summary) takes a place for itself, or, once it has waited a moment,
borrows a run's place in the gap between two of that run's requests.

Everything but :meth:`Line.take` and :meth:`Line.open` is synchronous, so each change is
settled before anything else runs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Protocol

from .served_timeout import in_line

#: How long a one-off request waits before it goes between a run's requests.
ONE_OFF_PATIENCE_S = 5.0
#: How long a run may go without a request, in a tool call, before a waiting run gets its
#: place. A run whose last prompt took longer to read keeps it that much longer.
IDLE_PATIENCE_S = 5.0


@dataclass(frozen=True)
class Endpoint:
    """One endpoint as the gate sees it. ``slots`` is how many requests the server says it
    serves at once, None when it doesn't say."""

    id: str
    name: str
    slots: int | None = None
    model: str = ""
    #: Shared by every endpoint one personal server answers for; empty for a hosted one.
    server: str = ""
    #: On this computer or its own network.
    personal: bool = False
    #: On this computer.
    loopback: bool = False

    @property
    def key(self) -> str:
        """The line this endpoint's requests wait in."""
        return self.server or self.id


class WaitListener(Protocol):
    """Hears how a run's wait for its place goes."""

    def queued(self, position: int, can_pause: bool) -> None:
        """The run is at ``position``. ``can_pause``: unattended work holds a place it could
        be asked to give up."""
        ...

    def resumed(self) -> None:
        """The run has the place it gave up back."""
        ...


@dataclass(eq=False)
class Place:
    """One claim on a server: a run's, for its turn, or a one-off request's."""

    line: Line
    endpoint: Endpoint
    rank: int
    seq: int
    #: May be asked to step aside: a run nobody is in front of.
    yields: bool = False
    one_off: bool = False
    listener: WaitListener | None = None

    held: bool = False
    #: The lease is over; requests still made under it are nobody's.
    closed: bool = False
    #: Asked to give the place up once no request is open.
    leaving: bool = False
    #: An operator's turn that gave its place up during a tool call and gets it back first.
    reclaims: bool = False
    #: Requests open on the server through this place.
    open: int = 0
    idle_since: float = 0.0
    #: How long the last prompt took to read: what losing the place costs.
    read_s: float = 0.0
    #: The size of the last prompt, 0 before the first.
    context_tokens: int = 0

    granted: asyncio.Future[None] | None = None
    waiting_since: float = 0.0
    #: The ``(position, can_pause)`` last told to the listener.
    told: tuple[int, bool] | None = None

    #: The one-off request borrowing this place, and the place a one-off borrows.
    guest: Place | None = None
    host: Place | None = None
    #: Set while no guest has the place.
    free: asyncio.Event = field(default_factory=asyncio.Event)
    #: Requests of this run waiting for its guest to finish.
    wanted: int = 0
    returning: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def order(self) -> tuple[int, int]:
        return self.rank, self.seq

    @property
    def idle(self) -> bool:
        return self.held and not self.one_off and not (self.open or self.guest or self.wanted)

    def outside(self) -> Place:
        """A stand-in that keeps this place's rank and holds nothing."""
        return replace(self, held=False, closed=True, listener=None, guest=None, host=None)


class Line:
    """``level`` answers how many places an endpoint's server has now, None for no limit."""

    def __init__(self, level: Callable[[Endpoint], int | None]) -> None:
        self._level: Callable[[Endpoint], int | None] = level
        self._held: list[Place] = []
        self._waiting: list[Place] = []
        # The slot count last reported for each model.
        self._slots: dict[str, int] = {}
        self._timer: asyncio.TimerHandle | None = None

    @property
    def held(self) -> int:
        return len(self._held)

    @property
    def waiting(self) -> int:
        return len(self._waiting)

    @property
    def wanted(self) -> bool:
        """Whether a run is waiting for a place."""
        return any(not place.one_off for place in self._waiting)

    # --- taking and giving up a place -----------------------------------------
    def fits(self, place: Place) -> bool:
        """Whether ``place`` could be taken now, ahead of nobody."""
        return not self._waiting and self._has_room(place)

    async def take(self, place: Place) -> None:
        """Wait in line for ``place``."""
        if place.endpoint.slots is not None:
            self._slots[place.endpoint.model] = place.endpoint.slots
        if self.fits(place):
            self._hold(place)
            return
        loop = asyncio.get_running_loop()
        granted = place.granted = loop.create_future()
        place.waiting_since = loop.time()
        place.told = None
        self._waiting.append(place)
        self._waiting.sort(key=lambda each: each.order)
        if place.reclaims:
            _ = self._ask_to_leave()
        self.serve()
        try:
            with in_line():
                await granted
        except asyncio.CancelledError:
            if granted.done() and not granted.cancelled():
                self.drop(place)
            elif place in self._waiting:
                self._waiting.remove(place)
                self.serve()
            raise
        finally:
            place.granted = None

    async def take_back(self, place: Place) -> None:
        """Wait for a place given up earlier; at once if it is still held."""
        async with place.returning:
            if place.held or place.closed:
                return
            await self.take(place)
            place.reclaims = False
            if place.told is not None and place.listener is not None:
                place.told = None
                place.listener.resumed()

    def drop(self, place: Place) -> None:
        """End ``place``, whatever state it is in."""
        host = place.host
        if host is not None:
            place.host = None
            host.guest = None
            host.idle_since = asyncio.get_running_loop().time()
            host.free.set()
            if host.leaving:
                self._give_up(host)
        elif place.held:
            guest = place.guest
            self._give_up(place)
            if guest is not None:
                # The guest is still on the server, so it now counts for itself.
                place.guest = None
                guest.host = None
                self._hold(guest)
        self.serve()

    def step_aside(self, place: Place) -> None:
        """Give ``place`` up now, or once its open requests end."""
        if not place.held:
            return
        if place.idle:
            self._give_up(place)
            self.serve()
        else:
            place.leaving = True

    # --- requests under a run's place -----------------------------------------
    async def open(self, place: Place) -> None:
        """Start a request under a run's place, taking the place back first if it was given
        up and letting a guest finish."""
        while not place.closed:
            if not place.held:
                await self.take_back(place)
            elif place.guest is None:
                break
            else:
                place.wanted += 1
                try:
                    with in_line():
                        _ = await place.free.wait()
                finally:
                    place.wanted -= 1
        place.open += 1

    def close(self, place: Place) -> None:
        """End a request started with :meth:`open`."""
        place.open -= 1
        place.idle_since = asyncio.get_running_loop().time()
        if place.leaving and place.idle:
            self._give_up(place)
        self.serve()

    # --- making room ----------------------------------------------------------
    def make_room(self) -> bool:
        """Have the least urgent unattended run step aside. False when none can."""
        asked = self._ask_to_leave()
        self.serve()
        return asked

    def promote(self, place: Place, rank: int) -> None:
        """Move ``place`` to ``rank`` and never ask it to step aside."""
        place.rank = rank
        place.yields = False
        place.leaving = False
        self._waiting.sort(key=lambda each: each.order)
        self.serve()

    def settle(self) -> None:
        """Act on a level that changed."""
        limits = [limit for each in self._held if (limit := self._limit(each.endpoint)) is not None]
        if limits:
            over = len(self._held) - min(limits)
            for _ in range(over - sum(each.leaving for each in self._held)):
                if not self._ask_to_leave(again=True):
                    break
        self.serve()

    def serve(self) -> None:
        """Hand out every place that can be, then tell the rest where they stand."""
        now = asyncio.get_running_loop().time()
        while True:
            self._admit_from_the_front()
            if not self._pass_on_an_idle_place(now):
                break
        for place in [each for each in self._waiting if each.one_off]:
            if now - place.waiting_since >= ONE_OFF_PATIENCE_S and (host := self._gap_for(place)):
                self._lend(host, place)
        self._announce()
        self._set_timer(now)

    # --- internals ------------------------------------------------------------
    def _limit(self, endpoint: Endpoint) -> int | None:
        bounds = [self._level(endpoint), self._slots.get(endpoint.model, endpoint.slots)]
        return min((bound for bound in bounds if bound is not None), default=None)

    def _has_room(self, place: Place) -> bool:
        limit = self._limit(place.endpoint)
        if limit is not None and len(self._held) >= limit:
            return False
        return self._shares_a_model(place, self._held)

    @staticmethod
    def _shares_a_model(place: Place, others: list[Place]) -> bool:
        """Two models at once on a personal server means two in its memory."""
        wanted = place.endpoint
        return not (wanted.personal and wanted.model) or all(
            other.endpoint.model in ("", wanted.model) for other in others
        )

    def _hold(self, place: Place) -> None:
        place.held = True
        place.free.set()
        place.idle_since = asyncio.get_running_loop().time()
        self._held.append(place)

    def _give_up(self, place: Place) -> None:
        self._held.remove(place)
        place.held = False
        place.leaving = False

    def _grant(self, place: Place) -> None:
        self._waiting.remove(place)
        if place.granted is not None:
            place.granted.set_result(None)

    def _admit_from_the_front(self) -> None:
        while self._waiting:
            head = self._waiting[0]
            # A cancelled waiter stays in line until its task next runs.
            if head.granted is None or head.granted.done():
                self._waiting.remove(head)
            elif self._has_room(head):
                self._grant(head)
                self._hold(head)
            else:
                return

    def _pass_on_an_idle_place(self, now: float) -> bool:
        if not self.wanted:
            return False
        long_idle = [each for each in self._held if each.idle and now >= self._idle_until(each)]
        if not long_idle:
            return False
        place = max(long_idle, key=lambda each: each.order)
        place.reclaims = not place.yields
        self._give_up(place)
        return True

    @staticmethod
    def _idle_until(place: Place) -> float:
        return place.idle_since + max(IDLE_PATIENCE_S, place.read_s)

    def _gap_for(self, one_off: Place) -> Place | None:
        """A run's place with no request open, if the server's open requests allow it."""
        busy = [each for each in self._held if not each.idle]
        if not self._shares_a_model(one_off, busy):
            return None
        return next((each for each in self._held if each.idle), None)

    def _lend(self, host: Place, one_off: Place) -> None:
        self._grant(one_off)
        host.guest = one_off
        host.free.clear()
        one_off.host = host

    def _ask_to_leave(self, *, again: bool = False) -> bool:
        """Ask the least urgent, newest unattended run to give its place up. One already
        asked counts, unless ``again`` wants another."""
        able = [each for each in self._held if each.yields]
        if not again and any(each.leaving for each in able):
            return True
        able = [each for each in able if not each.leaving]
        if not able:
            return False
        place = max(able, key=lambda each: each.order)
        if place.idle:
            self._give_up(place)
        else:
            place.leaving = True
        return True

    def _announce(self) -> None:
        pausable = any(each.yields and not each.leaving for each in self._held)
        for position, place in enumerate(self._waiting, start=1):
            state = position, pausable and not place.yields and not place.one_off
            if place.told != state:
                place.told = state
                if place.listener is not None:
                    place.listener.queued(*state)

    def _set_timer(self, now: float) -> None:
        """Serve again when the next patience runs out."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        due = [each.waiting_since + ONE_OFF_PATIENCE_S for each in self._waiting if each.one_off]
        if self.wanted:
            due += [self._idle_until(each) for each in self._held if each.idle]
        ahead = [when for when in due if when > now]
        if ahead:
            self._timer = asyncio.get_running_loop().call_at(min(ahead), self.serve)
