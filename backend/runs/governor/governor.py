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

import logging
import statistics
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from core.host_load import HostReading

from ..endpoint_place import Endpoint
from .host import HostWatch, Strain
from .learner import Learner, Served, Standing

logger = logging.getLogger(__name__)

TICK_S = 2.0
#: A first output this many times later than expected is stuck, and never sooner than
#: :data:`STUCK_FLOOR_S`.
LATE_FACTOR = 3.0
#: A stream silent this many times longer than any of the server's last few was is stuck.
SILENT_FACTOR = 3.0
STUCK_FLOOR_S = 30.0
#: A trial ends at once when requests at least this old gain less than this between them. A
#: level already earned is given longer before the same is held against it.
CRAWL_AFTER_S = 20.0
KEPT_CRAWL_AFTER_S = 60.0
CRAWL_GAIN = 0.6
#: How long one request alone may have this computer short of memory before it is said.
TOO_MUCH_AFTER_S = 60.0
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

    def __init__(
        self, server: _Server, endpoint: Endpoint, context: int, before: int, interrupted: bool
    ) -> None:
        self._server: _Server = server
        #: Another run has used the server since this run's previous prompt.
        self.interrupted: bool = interrupted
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
        #: How many tokens a streamed response has produced so far, roughly.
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
    personal: bool
    loopback: bool
    learner: Learner
    clock: Callable[[], float]
    awake: _Awake
    changed: Callable[[str], None]
    want_more: Callable[[_Server, Endpoint], None]
    ended: Callable[[_Server], None]
    open: list[OpenRequest] = field(default_factory=list)
    gaps: deque[float] = field(default_factory=lambda: deque[float](maxlen=8))
    #: Whether a run's prompt was still cached, the last times another run came between.
    survived: deque[bool] = field(default_factory=lambda: deque[bool](maxlen=8))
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
        self.ended(self)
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
        company = self.company(request)
        fresh = context - cached
        if request.interrupted and request.before_tokens:
            self._note_survival(request, context, cached, first_s if company < 1.1 else None)
        grown = self.unread(request, context)
        new = grown if grown < context else fresh
        if request.first_at is not None:
            # The last wait counts too: a tool call can be held back until it is whole.
            self.gaps.append(max(request.longest_gap_s, now - request.last_output_at))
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
                company=company,
                peak=request.peak,
            )
        )
        self.want_more(self, request.endpoint)
        if self.learner.level != before:
            self.changed(self.key)

    def unread(self, request: OpenRequest, context: int) -> int:
        """How much of a ``context``-token prompt the server has to read for ``request``, going
        by what its run sent before and whether this server keeps that between runs."""
        kept = not request.interrupted or sum(self.survived) * 2 >= len(self.survived)
        grown = context - request.before_tokens
        return grown if kept and request.before_tokens and grown > 0 else context

    def unread_at_most(self, request: OpenRequest) -> int:
        """As :meth:`unread`, allowing for a lost cache on a server that has lost one lately,
        even while the run kept its place."""
        whole = request.context_tokens
        return self.unread(request, whole) if all(self.survived) else whole

    def leftover(self, request: OpenRequest) -> bool:
        """Whether ``request`` is from a bigger crowd than the level now allows, so its
        slowness says nothing about the level."""
        level = self.learner.level
        return level is not None and request.peak > level

    def _note_survival(
        self, request: OpenRequest, context: int, cached: int, first_s: float | None
    ) -> None:
        """Record whether the run's prompt was still cached after another run's turn: from
        what the server reports, else from how soon a request on its own got its answer."""
        if cached:
            self.survived.append(cached * 2 >= request.before_tokens)
            return
        reading_s = self.learner.reading_s(request.endpoint.model, context)
        if reading_s and first_s is not None:
            self.survived.append(first_s * 2 < reading_s)

    def failed(self, request: OpenRequest, reason: str) -> None:
        in_flight = len(self.open)
        if self.close(request):
            self.overloaded(reason, in_flight)

    def overloaded(self, reason: str, in_flight: int) -> None:
        before = self.learner.level
        self.learner.overloaded(reason, in_flight)
        if self.learner.level != before:
            self.changed(self.key)

    def longest_gap_s(self) -> float:
        return max(self.gaps, default=0.0)


class Governor:
    """``clock`` is monotonic seconds and ``wall`` the time of day, injectable for tests."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        host: Callable[[], HostReading] = HostReading,
    ) -> None:
        self._clock: Callable[[], float] = clock
        self._awake: _Awake = _Awake(clock, wall)
        self._host: Callable[[], HostReading] = host
        self._watch: HostWatch = HostWatch()
        self._servers: dict[str, _Server] = {}
        self._lines: Lines | None = None
        self._strain_changed: Callable[[], None] | None = None
        self._ticked_at: float = clock()
        # Since when one request on this computer has been all there was to ease the strain.
        self._alone_since: float | None = None

    def attach(self, lines: Lines) -> None:
        """Tell ``lines`` when a server's level changes."""
        self._lines = lines

    def on_strain_change(self, listener: Callable[[], None]) -> None:
        """Call ``listener`` when this computer becomes strained, or stops being. The latest
        listener replaces the one before."""
        self._strain_changed = listener

    @property
    def strain(self) -> Strain | None:
        """What this computer is short of; None when it is coping."""
        return self._watch.strain

    @property
    def too_much_alone(self) -> str | None:
        """The model that has this computer short of memory with nothing beside it, once it
        has for a minute. No schedule can help with that."""
        since = self._alone_since
        if since is None or self._clock() - since < TOO_MUCH_AFTER_S:
            return None
        here = [each for server in self._here() for each in server.open]
        return here[0].endpoint.model if here else None

    def level(self, endpoint: Endpoint) -> int | None:
        """How many requests ``endpoint``'s server should have now; None is no limit."""
        server = self._server(endpoint)
        if self.strain == "memory" and server.loopback:
            others = any(each.open for each in self._here() if each is not server)
            return 0 if others else 1
        return server.learner.level

    def standing(self, endpoint: Endpoint) -> Standing:
        """What is known about ``endpoint``'s server."""
        return self._server(endpoint).learner.standing()

    def sent(
        self,
        endpoint: Endpoint,
        *,
        context_tokens: int,
        before_tokens: int,
        interrupted: bool = False,
    ) -> OpenRequest:
        """Follow a request that is about to be sent.

        Args:
            endpoint: Where it goes.
            context_tokens: An estimate of the whole prompt.
            before_tokens: The size of the same run's previous prompt, 0 when there was none.
            interrupted: Whether another run has used the server since that prompt.
        """
        server = self._server(endpoint)
        request = OpenRequest(server, endpoint, context_tokens, before_tokens, interrupted)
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
        self._look_at_the_host(now)

    def _here(self) -> list[_Server]:
        """The servers on this computer."""
        return [server for server in self._servers.values() if server.loopback]

    def _look_at_the_host(self, now: float) -> None:
        before = self.strain
        self._watch.see(self._host(), now)
        if self.strain != before:
            logger.info("this computer: strain %s -> %s", before, self.strain)
            if self.strain is not None:
                for server in self._here():
                    server.learner.fail_trial(f"this computer is short of {self.strain}")
            for key in self._servers:
                self._changed(key)
            if self._strain_changed is not None:
                self._strain_changed()
        lone = self.strain == "memory" and sum(len(each.open) for each in self._here()) == 1
        if not lone:
            self._alone_since = None
        elif self._alone_since is None:
            self._alone_since = now

    def _ended(self, server: _Server) -> None:
        """Let another server on this computer have its turn while memory is short."""
        if self.strain == "memory" and server.loopback:
            for each in self._here():
                if each is not server:
                    self._changed(each.key)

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
        if server.learner.trying:
            if self._crawls(server, CRAWL_AFTER_S):
                server.learner.fail_trial("its requests were crawling")
        elif server.personal and self._crawls(server, KEPT_CRAWL_AFTER_S):
            server.overloaded("crawling requests", len(server.open))
        if server.learner.level != before:
            self._changed(server.key)
        self._want_more(server, server.open[0].endpoint)

    def _crawls(self, server: _Server, after_s: float) -> bool:
        """Whether the requests open for ``after_s`` do clearly less than one alone would. Each is
        credited with its whole prompt read, so one that has said nothing yet looks better
        than it is."""
        now = self._clock()
        gains: list[float] = []
        trying = server.learner.trying
        for request in server.open:
            if server.leftover(request):
                continue
            lived = now - request.sent_at
            alone = server.learner.alone_s(
                request.endpoint.model,
                context=request.context_tokens,
                new=server.unread(request, request.context_tokens)
                if trying
                else server.unread_at_most(request),
                written=request.produced,
            )
            old_enough = lived >= after_s and request.peak > 1
            if old_enough and request.probe is not None and alone is not None:
                gains.append(server.company(request) * alone / lived)
        return len(gains) > 1 and statistics.median(gains) < CRAWL_GAIN

    def _stuck(self, server: _Server) -> str | None:
        # A hosted server says when it has too much; its silence is a model thinking.
        if not server.personal:
            return None
        now = self._clock()
        # One that isn't streamed says nothing until it is done, however well it goes.
        streams = [each for each in server.open if each.probe is not None]
        if any(server.leftover(each) for each in streams):
            return None
        reading = [each for each in streams if each.first_at is None]
        alone = [
            server.learner.reading_s(each.endpoint.model, server.unread_at_most(each))
            for each in reading
        ]
        # A server may read them one after another, so each can wait for all of them.
        together = sum(each or 0.0 for each in alone)
        for request, own in zip(reading, alone, strict=True):
            if own is None:
                continue
            due = max(STUCK_FLOOR_S, LATE_FACTOR * max(together, own * len(server.open)))
            if now - request.sent_at > due:
                return f"a first output {now - request.sent_at:.0f}s late"
        # A server can hold every stream while it reads one long prompt.
        if reading:
            return None
        limit = max(STUCK_FLOOR_S, SILENT_FACTOR * server.longest_gap_s())
        for request in streams:
            if now - request.last_output_at > limit:
                return f"a stream silent for {now - request.last_output_at:.0f}s"
        return None

    def _want_more(self, server: _Server, endpoint: Endpoint) -> None:
        """Try a higher level if somebody is waiting for one."""
        if self._lines is None or (server.loopback and self.strain is not None):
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
                endpoint.key,
                endpoint.personal,
                endpoint.loopback,
                learner,
                self._clock,
                self._awake,
                changed=self._changed,
                want_more=self._want_more,
                ended=self._ended,
            )
            self._servers[endpoint.key] = server
        return server
