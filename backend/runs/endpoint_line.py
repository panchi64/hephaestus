"""One model server's line: who has a place on it, who waits, and who steps aside.

A **place** is one unit of the server's level. A run takes one for its whole turn, because
another run's request between two of its own costs it the server's prompt cache, but it can
give the place up between requests and take it back before its next one. A **one-off**
request (a title, a summary) takes a place for itself, or, once it has waited a moment,
borrows a run's place in the gap between two of that run's requests.

The level also bounds the requests themselves, since one run can make several at once.

Everything but :meth:`Line.take` and :meth:`Line.open` is synchronous, so each change is
settled before anything else runs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from .endpoint_place import Endpoint, Place
from .served_timeout import in_line

#: How long a one-off request waits before it goes between a run's requests.
ONE_OFF_PATIENCE_S = 5.0
#: How long a run may go without a request, in a tool call, before a waiting run gets its
#: place. A run whose last prompt took longer to read keeps it that much longer.
IDLE_PATIENCE_S = 5.0


class Line:
    """``level`` answers how many places an endpoint's server has now, None for no limit."""

    def __init__(self, level: Callable[[Endpoint], int | None]) -> None:
        self._level: Callable[[Endpoint], int | None] = level
        self._held: list[Place] = []
        self._waiting: list[Place] = []
        # The slot count last reported for each model.
        self._slots: dict[str, int] = {}
        self._timer: asyncio.TimerHandle | None = None
        # Requests of runs that have a place, waiting for the server to have less to do.
        self._openers: list[asyncio.Future[None]] = []

    @property
    def held(self) -> int:
        return len(self._held)

    @property
    def waiting(self) -> int:
        """Runs and requests that would use another place."""
        return len(self._waiting) + sum(not turn.done() for turn in self._openers)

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
            _ = self.make_room(place)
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
        with in_line():
            _ = await place.returning.acquire()
        try:
            if place.held or place.closed:
                return
            await self.take(place)
            place.reclaims = False
            if place.told is not None and place.listener is not None:
                place.told = None
                place.listener.resumed()
        finally:
            place.returning.release()

    def drop(self, place: Place) -> None:
        """End ``place``, whatever state it is in."""
        if place in self._waiting:
            # Its lease ended while a task it started still waited for the place.
            self._grant(place)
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
        up, letting a guest finish, and waiting while the server has all it should: one run
        can ask for several things at once."""
        while not place.closed:
            if not place.held:
                await self.take_back(place)
            elif place.leaving and not (place.open or place.guest):
                self._give_up(place)
                self.serve()
            elif place.guest is not None:
                await self._while_wanted(place, place.free.wait())
            elif not self._may_open(place.endpoint):
                turn = asyncio.get_running_loop().create_future()
                self._openers.append(turn)
                await self._while_wanted(place, turn)
            else:
                break
        place.open += 1

    async def _while_wanted(self, place: Place, turn: Awaitable[object]) -> None:
        """Wait for ``turn``, with ``place`` counted as in use meanwhile."""
        place.wanted += 1
        try:
            with in_line():
                _ = await turn
        except asyncio.CancelledError:
            place.wanted -= 1
            self.serve()
            raise
        place.wanted -= 1

    def close(self, place: Place) -> None:
        """End a request started with :meth:`open`."""
        place.open -= 1
        place.idle_since = asyncio.get_running_loop().time()
        if place.leaving and place.idle:
            self._give_up(place)
        self.serve()

    # --- making room ----------------------------------------------------------
    def make_room(self, place: Place) -> bool:
        """Have unattended runs step aside, least urgent first, until ``place`` would fit.
        False, with nobody asked, when even all of them leaving wouldn't do it."""
        if not self._could_fit(place):
            return False
        while not self._fits_beside(place, self._staying()):
            if not self._ask_to_leave():
                break
        self.serve()
        return True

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
                if not self._ask_to_leave():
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
            waiting = place.granted is not None and not place.granted.done()
            patient = now - place.waiting_since >= ONE_OFF_PATIENCE_S
            if waiting and patient and (host := self._gap_for(place)):
                self._lend(host, place)
        # Each looks again for itself, in the order they came.
        openers, self._openers = self._openers, []
        for turn in openers:
            if not turn.done():
                turn.set_result(None)
        self._announce()
        self._set_timer(now)

    # --- internals ------------------------------------------------------------
    def _limit(self, endpoint: Endpoint) -> int | None:
        bounds = [self._level(endpoint), self._slots.get(endpoint.model, endpoint.slots)]
        return min((bound for bound in bounds if bound is not None), default=None)

    @property
    def _opened(self) -> int:
        """Requests on the server: a run's own, and each one-off's."""
        return sum(
            1 if each.one_off else each.open + (each.guest is not None) for each in self._held
        )

    def _may_open(self, endpoint: Endpoint) -> bool:
        limit = self._limit(endpoint)
        return limit is None or self._opened < limit

    def _has_room(self, place: Place) -> bool:
        if place.one_off and not self._may_open(place.endpoint):
            return False
        return self._fits_beside(place, self._held)

    def _fits_beside(self, place: Place, others: list[Place]) -> bool:
        limit = self._limit(place.endpoint)
        if limit is not None and len(others) >= limit:
            return False
        return self._shares_a_model(place, others)

    def _staying(self) -> list[Place]:
        return [each for each in self._held if not each.leaving]

    def _could_fit(self, place: Place) -> bool:
        """Whether ``place`` would fit with every unattended run out of the way."""
        return self._fits_beside(place, [each for each in self._held if not each.yields])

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
        place.interrupted = True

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
        if not self._shares_a_model(one_off, busy) or not self._may_open(one_off.endpoint):
            return None
        return next((each for each in self._held if each.idle), None)

    def _lend(self, host: Place, one_off: Place) -> None:
        self._grant(one_off)
        host.interrupted = True
        host.guest = one_off
        host.free.clear()
        one_off.host = host

    def _ask_to_leave(self) -> bool:
        """Ask the least urgent, newest unattended run not asked yet to give its place up."""
        able = [each for each in self._staying() if each.yields]
        if not able:
            return False
        place = max(able, key=lambda each: each.order)
        if place.idle:
            self._give_up(place)
        else:
            place.leaving = True
        return True

    def _announce(self) -> None:
        for position, place in enumerate(self._waiting, start=1):
            can_pause = (
                not (place.yields or place.one_off)
                and not self._fits_beside(place, self._staying())
                and self._could_fit(place)
            )
            state = position, can_pause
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
