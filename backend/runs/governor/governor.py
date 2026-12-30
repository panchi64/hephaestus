"""Decides how much model work runs at once, from the requests that were sent.

The gate (`runs/endpoint_gate.py`) asks :meth:`Governor.level` before handing out a place;
the gated model reports each request it sends (:meth:`Governor.sent`) and how it ended. A
periodic :meth:`Governor.tick` notices requests that are stuck.

**A person being away is never evidence.** The only inputs are requests on a server and the
time they spend there. A parked approval, a tool that waits for somebody and an idle
workspace have no request open, so there is nothing here for them to change. A request open
while the computer slept, or that was stopped, is dropped without being judged.
"""

from __future__ import annotations

import statistics
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..endpoint_line import Endpoint
from .learner import Learner, Served, Standing

TICK_S = 2.0
#: A first output this many times later than expected is stuck, and never sooner than
#: :data:`STUCK_FLOOR_S`.
LATE_FACTOR = 3.0
#: A stream silent this many times longer than the server's usual longest gap is stuck.
SILENT_FACTOR = 10.0
STUCK_FLOOR_S = 30.0
#: A trial ends at once when requests at least this old gain less than this between them.
CRAWL_AFTER_S = 20.0
CRAWL_GAIN = 0.6
#: The wall clock running this far ahead of the monotonic one means the computer slept, and
#: a tick this late that the app itself was held up. Neither says anything about a server.
SLEPT_S = 5.0
#: How long after a sleep failures are put down to the network coming back.
WAKING_S = 60.0


class Lines(Protocol):
    """What the governor needs from the gate."""

    def snapshot(self, key: str) -> tuple[int, int]: ...

    def settle(self, key: str) -> None: ...


class OpenRequest:
    """One request on a server, from being sent until it ends. The first ending counts."""

    def __init__(self, server: _Server, endpoint: Endpoint, context: int, before: int) -> None:
        self._server: _Server = server
        self.endpoint: Endpoint = endpoint
        #: The prompt's size as estimated on sending.
        self.context_tokens: int = context
        #: The size of this run's previous prompt, 0 when there was none.
        self.before_tokens: int = before
        self.sent_at: float = server.clock()
        self.crowd_at_start: float = server.crowd()
        self.peak: int = 1
        self.first_at: float | None = None
        self.last_output_at: float = self.sent_at
        self.longest_gap_s: float = 0.0
        #: How many tokens the open stream has produced so far, roughly.
        self.probe: Callable[[], int] | None = None
        self.produced: int = 0

    def output(self) -> None:
        """The server sent something."""
        now = self._server.clock()
        if self.first_at is None:
            self.first_at = now
        else:
            self.longest_gap_s = max(self.longest_gap_s, now - self.last_output_at)
        self.last_output_at = now

    def finished(
        self, *, context: int, cached: int, written: int, first_s: float | None = None
    ) -> None:
        """The whole response arrived.

        Args:
            context: Prompt tokens, as the server reported them.
            cached: How many of those it had cached; 0 when it doesn't say.
            written: Output tokens.
            first_s: How long the first output took; None when it came in one piece.
        """
        if self._server.awake.throughout(self.sent_at):
            self._server.finished(self, context, cached, written, first_s)
        else:
            self.discarded()

    def overloaded(self, reason: str) -> None:
        """The server turned the request away, dropped it or ran out of time."""
        if self._server.awake.throughout(self.sent_at):
            self._server.failed(self, reason)
        else:
            self.discarded()

    def discarded(self) -> None:
        """The request ended in a way that says nothing about the server."""
        _ = self._server.close(self)


class _Awake:
    """Notices that the computer slept: its monotonic clock stops then, and the wall clock
    does not."""

    def __init__(self, clock: Callable[[], float], wall: Callable[[], float]) -> None:
        self._clock: Callable[[], float] = clock
        self._wall: Callable[[], float] = wall
        self._ahead: float = wall() - clock()
        self._woke_at: float | None = None

    def look(self) -> None:
        ahead = self._wall() - self._clock()
        if ahead - self._ahead > SLEPT_S:
            self._woke_at = self._clock()
        self._ahead = ahead

    def throughout(self, since: float) -> bool:
        """Whether the computer has been up since ``since``, and for a while before it."""
        self.look()
        return self._woke_at is None or since > self._woke_at + WAKING_S


@dataclass(eq=False)
class _Server:
    key: str
    learner: Learner
    clock: Callable[[], float]
    awake: _Awake
    changed: Callable[[str], None]
    want_more: Callable[[_Server, Endpoint], None]
    open: list[OpenRequest] = field(default_factory=list)
    gaps: deque[float] = field(default_factory=lambda: deque[float](maxlen=8))
    # Requests in flight summed over time, so a request's average company is one subtraction.
    _crowd: float = 0.0
    _crowd_at: float = 0.0

    def crowd(self) -> float:
        now = self.clock()
        self._crowd += len(self.open) * (now - self._crowd_at)
        self._crowd_at = now
        return self._crowd

    def add(self, request: OpenRequest) -> None:
        self.open.append(request)
        for each in self.open:
            each.peak = max(each.peak, len(self.open))

    def company(self, request: OpenRequest) -> float:
        """Requests in flight, ``request`` included, averaged since it was sent."""
        lived = self.clock() - request.sent_at
        return max(1.0, (self.crowd() - request.crowd_at_start) / lived) if lived > 0 else 1.0

    def close(self, request: OpenRequest) -> bool:
        """Take ``request`` off the server. False when it had already ended."""
        if request not in self.open:
            return False
        _ = self.crowd()
        self.open.remove(request)
        return True

    def finished(
        self, request: OpenRequest, context: int, cached: int, written: int, first_s: float | None
    ) -> None:
        if not self.close(request):
            return
        now = self.clock()
        total_s = now - request.sent_at
        if total_s <= 0 or written <= 0:
            return
        grown = context - request.before_tokens
        fresh = context - cached
        new = grown if request.before_tokens and grown > 0 else fresh
        if request.longest_gap_s:
            self.gaps.append(request.longest_gap_s)
        before = self.learner.level
        self.learner.served(
            Served(
                model=request.endpoint.model,
                context_tokens=context,
                new_tokens=new,
                # A server that reports nothing cached may only not be saying.
                read_tokens=fresh if cached else new,
                written_tokens=written,
                total_s=total_s,
                first_s=first_s,
                company=self.company(request),
                peak=request.peak,
            )
        )
        self.want_more(self, request.endpoint)
        if self.learner.level != before:
            self.changed(self.key)

    def failed(self, request: OpenRequest, reason: str) -> None:
        in_flight = len(self.open)
        if self.close(request):
            self.overloaded(reason, in_flight)

    def overloaded(self, reason: str, in_flight: int) -> None:
        before = self.learner.level
        self.learner.overloaded(reason, in_flight)
        if self.learner.level != before:
            self.changed(self.key)

    def usual_gap_s(self) -> float:
        return statistics.median(self.gaps) if self.gaps else 0.0


class Governor:
    """``clock`` is monotonic seconds and ``wall`` the time of day, injectable for tests."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self._clock: Callable[[], float] = clock
        self._awake: _Awake = _Awake(clock, wall)
        self._servers: dict[str, _Server] = {}
        self._lines: Lines | None = None
        self._ticked_at: float = clock()

    def attach(self, lines: Lines) -> None:
        """Tell ``lines`` when a server's level changes."""
        self._lines = lines

    def level(self, endpoint: Endpoint) -> int | None:
        """How many requests ``endpoint``'s server should have now; None is no limit."""
        return self._server(endpoint).learner.level

    def standing(self, endpoint: Endpoint) -> Standing:
        """What is known about ``endpoint``'s server."""
        return self._server(endpoint).learner.standing()

    def sent(self, endpoint: Endpoint, *, context_tokens: int, before_tokens: int) -> OpenRequest:
        """Follow a request that is about to be sent.

        Args:
            endpoint: Where it goes.
            context_tokens: An estimate of the whole prompt.
            before_tokens: The size of the same run's previous prompt, 0 when there was none.
        """
        server = self._server(endpoint)
        request = OpenRequest(server, endpoint, context_tokens, before_tokens)
        server.add(request)
        return request

    async def tick(self) -> None:
        """Look at what is open. Called every :data:`TICK_S`."""
        now = self._clock()
        passed = now - self._ticked_at
        self._ticked_at = now
        self._awake.look()
        for server in self._servers.values():
            stale = [each for each in server.open if not self._awake.throughout(each.sent_at)]
            # A late tick means the app was held up, so nothing read these streams meanwhile.
            if passed > TICK_S + SLEPT_S:
                stale = list(server.open)
            for request in stale:
                request.discarded()
            self._look_at(server, passed)

    def _look_at(self, server: _Server, passed: float) -> None:
        if not server.open:
            return
        for request in server.open:
            if request.probe is not None and (produced := request.probe()) != request.produced:
                request.produced = produced
                request.output()
        before = server.learner.level
        server.learner.tick(passed, len(server.open))
        if len(server.open) > 1 and (reason := self._stuck(server)):
            server.overloaded(reason, len(server.open))
        if server.learner.trying and self._crawls(server):
            server.learner.fail_trial("its requests were crawling")
        if server.learner.level != before:
            self._changed(server.key)
        self._want_more(server, server.open[0].endpoint)

    def _crawls(self, server: _Server) -> bool:
        """Whether the open requests together do clearly less than one alone would. Each is
        credited with its whole prompt read, so one that has said nothing yet looks better
        than it is."""
        now = self._clock()
        gains: list[float] = []
        for request in server.open:
            lived = now - request.sent_at
            alone = server.learner.alone_s(
                request.endpoint.model,
                context=request.context_tokens,
                new=request.context_tokens - request.before_tokens,
                written=request.produced,
            )
            if lived >= CRAWL_AFTER_S and request.peak > 1 and alone is not None:
                gains.append(server.company(request) * alone / lived)
        return len(gains) > 1 and statistics.median(gains) < CRAWL_GAIN

    def _stuck(self, server: _Server) -> str | None:
        now = self._clock()
        reading = [each for each in server.open if each.first_at is None]
        for request in reading:
            alone = server.learner.reading_s(request.endpoint.model, request.context_tokens)
            if alone is None:
                continue
            due = max(STUCK_FLOOR_S, LATE_FACTOR * alone * len(server.open))
            if now - request.sent_at > due:
                return f"a first output {now - request.sent_at:.0f}s late"
        # A server can hold every stream while it reads one long prompt.
        if reading:
            return None
        limit = max(STUCK_FLOOR_S, SILENT_FACTOR * server.usual_gap_s())
        for request in server.open:
            if now - request.last_output_at > limit:
                return f"a stream silent for {now - request.last_output_at:.0f}s"
        return None

    def _want_more(self, server: _Server, endpoint: Endpoint) -> None:
        """Try a higher level if somebody is waiting for one."""
        if self._lines is None:
            return
        held, waiting = self._lines.snapshot(server.key)
        if not waiting:
            return
        before = server.learner.level
        server.learner.try_more(endpoint.model, held + waiting, endpoint.slots)
        if server.learner.level != before:
            self._changed(server.key)

    def _changed(self, key: str) -> None:
        if self._lines is not None:
            self._lines.settle(key)

    def _server(self, endpoint: Endpoint) -> _Server:
        server = self._servers.get(endpoint.key)
        if server is None:
            learner = Learner(endpoint.name, personal=endpoint.personal, clock=self._clock)
            server = _Server(
                endpoint.key, learner, self._clock, self._awake, self._changed, self._want_more
            )
            self._servers[endpoint.key] = server
        return server
