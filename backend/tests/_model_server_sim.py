"""A model server and the agents that use it, simulated on a fake clock.

It drives the real :class:`~runs.governor.Governor`. The agents behave as turns do: a long
first prompt, then short additions, short replies, and gaps of tool work in between.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from runs import Endpoint
from runs.governor import TICK_S, Governor, OpenRequest

STEP_S = 0.5
READ_SPEED = 500.0
WRITE_SPEED = 30.0
#: The part of every prompt that is the same for all agents, and so stays cached.
SHARED_PREFIX = 3_000

#: The server's total throughput with this many requests on it, one alone being 1.0.
type Throughput = Callable[[int], float]


class FakeClock:
    def __init__(self) -> None:
        self.now: float = 1000.0
        #: How far the time of day has run ahead of the monotonic clock.
        self.slept: float = 0.0

    def clock(self) -> float:
        return self.now

    def wall(self) -> float:
        return self.now + self.slept


@dataclass(eq=False)
class _Agent:
    context: int
    #: Working on a tool until then.
    busy_until: float = 0.0
    held: bool = False
    before: int = 0
    #: Gave its place up since then.
    interrupted: bool = False
    cached: int = 0
    request: OpenRequest | None = None
    to_read: float = 0.0
    to_write: float = 0.0
    written: float = 0.0
    speed: float = 1.0


@dataclass(frozen=True)
class ServerSpec:
    throughput: Throughput
    agents: int
    personal: bool = True
    slots: int | None = None
    #: Refuse a request sent while this many would be open.
    refuse_at: int | None = None
    #: One at a time: the rest wait inside the server.
    serial: bool = False
    #: The server reports how much of a prompt it had cached.
    reports_cache: bool = True
    #: Only the agents served last, as many as the level, still have their prompt cached.
    evicts: bool = False


class Simulation:
    def __init__(self, seed: int, spec: ServerSpec) -> None:
        self.spec: ServerSpec = spec
        self.clock: FakeClock = FakeClock()
        self.levels: list[int | None] = []
        self.refused: int = 0
        self.most_open: int = 0
        self.away: bool = False
        self.random: random.Random = random.Random(seed)
        self.governor: Governor = Governor(clock=self.clock.clock, wall=self.clock.wall)
        self.governor.attach(self)
        self.endpoint: Endpoint = Endpoint(
            id="sim", name="sim", model="m", slots=spec.slots, personal=spec.personal
        )
        self.crew: list[_Agent] = [
            _Agent(context=self.random.randint(4_000, 12_000)) for _ in range(spec.agents)
        ]
        self._line: list[_Agent] = []
        self._recent: list[_Agent] = []
        self._ticked: float = self.clock.now

    @property
    def open(self) -> int:
        return sum(agent.request is not None for agent in self.crew)

    async def wait_on_somebody(self) -> None:
        """Let open requests finish; from then on no agent asks for anything."""
        self.away = True
        for agent in self.crew:
            agent.busy_until = math.inf
        while self.open:
            await self.run(STEP_S)

    def answered(self) -> None:
        self.away = False
        for agent in self.crew:
            agent.busy_until = self.clock.now

    # --- what the governor sees of the gate -----------------------------------
    def snapshot(self, key: str) -> tuple[int, int]:
        assert key == self.endpoint.key
        return sum(agent.held for agent in self.crew), len(self._line)

    def settle(self, key: str) -> None:
        assert key == self.endpoint.key
        held = [agent for agent in self.crew if agent.held and agent.request is None]
        limit = self._limit()
        while held and limit is not None and self.snapshot(key)[0] > limit:
            self._give_up(held.pop())

    @staticmethod
    def _give_up(agent: _Agent) -> None:
        agent.held = False
        agent.interrupted = True

    # --- running --------------------------------------------------------------
    async def run(self, seconds: float) -> None:
        for _ in range(int(seconds / STEP_S)):
            self.clock.now += STEP_S
            self._ask()
            self._serve()
            if self.clock.now - self._ticked >= TICK_S:
                self._ticked = self.clock.now
                await self.governor.tick()
            self.levels.append(self.governor.level(self.endpoint))

    def usual_level(self, *, last: float = 0.5) -> int | None:
        """The level held longest over the last part of the run."""
        tail = self.levels[int(len(self.levels) * (1 - last)) :]
        return Counter(tail).most_common(1)[0][0]

    def _limit(self) -> int | None:
        level = self.governor.level(self.endpoint)
        bounds = [bound for bound in (level, self.spec.slots) if bound is not None]
        return min(bounds, default=None)

    def _ask(self) -> None:
        now = self.clock.now
        for agent in self.crew:
            if agent.request is None and now >= agent.busy_until and not agent.held:
                if agent not in self._line:
                    self._line.append(agent)
        limit = self._limit()
        while self._line and (limit is None or self.snapshot("sim")[0] < limit):
            self._line.pop(0).held = True
        for agent in self.crew:
            if agent.held and agent.request is None and now >= agent.busy_until:
                self._send(agent)

    def _send(self, agent: _Agent) -> None:
        opened = self.open
        added = agent.context if not agent.before else int(math.exp(self.random.uniform(4.5, 8)))
        if agent.before:
            agent.context += added
        kept = self._recent[-max(1, self._limit() or len(self.crew)) :]
        evicted = self.spec.evicts and bool(agent.before) and agent not in kept
        if evicted:
            added = agent.context - SHARED_PREFIX
        self._recent = [*(each for each in self._recent if each is not agent), agent]
        request = self.governor.sent(
            self.endpoint,
            context_tokens=agent.context,
            before_tokens=agent.before,
            interrupted=agent.interrupted,
        )
        agent.interrupted = False
        if self.spec.refuse_at is not None and opened + 1 >= self.spec.refuse_at:
            self.refused += 1
            request.overloaded("429")
            agent.busy_until = self.clock.now + self.random.uniform(2, 8)
            return
        self.most_open = max(self.most_open, opened + 1)
        request.probe = lambda: int(agent.written)
        agent.request = request
        agent.cached = agent.context - added
        agent.to_read = float(added)
        agent.to_write = float(self.random.randint(40, 700))
        agent.written = 0.0
        agent.speed = math.exp(self.random.gauss(0, 0.12))

    def _serve(self) -> None:
        opened = [agent for agent in self.crew if agent.request is not None]
        if not opened:
            return
        share = self.spec.throughput(len(opened)) / len(opened)
        active = opened
        if self.spec.serial:
            share = 1.0
            active = [min(opened, key=lambda each: each.request.sent_at if each.request else 0.0)]
        for agent in active:
            left = STEP_S * share * agent.speed
            if agent.to_read > 0:
                spent = min(left, agent.to_read / READ_SPEED)
                agent.to_read -= spent * READ_SPEED
                left -= spent
            if agent.to_read <= 1e-6 and left > 0:
                agent.written += left * WRITE_SPEED
            if agent.written > 0 and agent.request is not None:
                agent.request.output()
            if agent.written >= agent.to_write:
                self._finish(agent)

    def _finish(self, agent: _Agent) -> None:
        assert agent.request is not None
        request, agent.request = agent.request, None
        cached = agent.cached if self.spec.reports_cache else 0
        written = int(agent.to_write)
        first_s = request.first_at - request.sent_at if request.first_at else None
        request.finished(context=agent.context, cached=cached, written=written, first_s=first_s)
        agent.before = agent.context
        agent.context += written
        gap = self.random.expovariate(1 / 12)
        agent.busy_until = math.inf if self.away else self.clock.now + gap
        if agent.context > 60_000:
            agent.context = self.random.randint(4_000, 12_000)
            agent.before = 0
        limit = self._limit()
        crowded = limit is not None and self.snapshot("sim")[0] > limit
        if crowded or (self._line and gap > 5):
            self._give_up(agent)
