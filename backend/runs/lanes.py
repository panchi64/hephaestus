"""Which queue a run waits in.

One pool of eight slots shared by everything was a bound on the *host*, not a policy
about *whose work matters*: a scheduled task firing at nine and two sub-agents the agent
launched for itself could hold every slot, and the operator's next message sat at the
gate behind them — queued, silent, and indistinguishable from a slow model.

So the pool is **carved into lanes** rather than replaced by them: there is one host
ceiling, and each lane caps how much of that ceiling its kind of work may take. A run picks
its lane from its own ``kind``; one the operator writes into while it waits moves to theirs.

**Lanes redistribute the ceiling; only the routine lane adds to it.** A pool per lane would
make the machine's real limit the *sum* of the lanes. The routine lane is the one
deliberate exception: its slots are a reservation the operator configures, so peak
concurrency is the ceiling plus that reservation. The operator is protected by the
unattended lanes being capped well below the ceiling: the slots they can never hold are
always there for a turn somebody is waiting on.

**The lanes are about who is waiting, not what the run does.** Every kind runs the same
chat orchestrator over the same tools; they differ in whether somebody is sitting in front
of the answer, or on a clock. ``interactive`` is the operator's own turn and gets the
widest lane. ``routine`` is a routine's run: it runs on a schedule the operator set and is
late the moment it waits, so its slots are **reserved on top of the ceiling** — routines
never take a slot from the operator, and the operator's turns can never fill a routine's.
``background`` is unattended work of any other kind. ``linked`` is a thread the agent
opened for itself (a sub-agent, or a turn its report woke), which is foreground for the
model and background for the operator, and gets its own lane so a burst of them can
neither starve the operator nor be starved by other unattended work.

An unrecognised kind lands in ``background``. That is the conservative direction: a kind
nobody mapped is far more likely to be new autonomous work than a turn the operator is
waiting on, and the one thing this module exists to prevent is unattended work crowding
out attended work.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from core.declarations import DeclaredTable

type Lane = Literal["interactive", "routine", "background", "linked"]

#: Every lane, in the order a readout should list them: most attended first.
LANES: tuple[Lane, ...] = ("interactive", "routine", "background", "linked")

#: What an unmapped kind waits in — see the module docstring.
DEFAULT_LANE: Lane = "background"


@dataclass(frozen=True)
class RunKind:
    """How runs submitted under one ``kind`` are queued and treated."""

    lane: Lane
    #: Composed by ``compose_turn``, so its orchestrator drains the queued-message inbox.
    #: Declared separately from the lane: a hand-started fold has a lane but is no turn,
    #: and one that drained the inbox would swallow a message sent while it ran.
    chat_turn: bool = False
    #: Someone is in front of it to answer a question or approve a plan.
    attended: bool = False


#: Run kind → treatment. Core seeds its own kinds; a feature declares the ones it submits
#: under on its manifest (``FeatureManifest.run_kinds``).
RUN_KINDS: DeclaredTable[str, RunKind] = DeclaredTable(
    "run kinds",
    {
        "chat": RunKind("interactive", chat_turn=True, attended=True),
        # A thread the agent opened from inside another one.
        "linked": RunKind("linked", chat_turn=True),
        # A thread continuing itself after a sub-agent reported. Nobody is in front of it,
        # so a burst of these must not queue the operator's own message.
        "wake": RunKind("linked", chat_turn=True),
        # The operator folding a thread by hand: watched, but nothing composes it.
        "compaction": RunKind("interactive", attended=True),
    },
)


def is_attended(kind: str) -> bool:
    spec = RUN_KINDS.get(kind)
    return spec is not None and spec.attended


def is_chat_turn(kind: str) -> bool:
    spec = RUN_KINDS.get(kind)
    return spec is not None and spec.chat_turn


def lane_for(kind: str) -> Lane:
    """The lane a run of this kind waits in. Never raises — a stored or forwarded kind
    can outlive the code that coined it, and an unknown one has to queue somewhere."""
    spec = RUN_KINDS.get(kind)
    return spec.lane if spec is not None else DEFAULT_LANE


@dataclass(frozen=True)
class LaneLimits:
    """The host ceiling, and how much of it each lane may take.

    Interactive keeps the number the single pool used to carry and caps at the ceiling
    itself, because a quiet host should hand the operator the whole machine. The
    autonomous lanes are deliberately narrower — their work has no one waiting on it and
    their whole failure mode is volume — and it is that narrowness, not extra slots, that
    keeps the operator out of the queue: see :attr:`attended_floor`.

    ``total`` is the ceiling and defaults to the interactive cap, so the one configured
    number that has always meant "how many runs may this host execute at once" still
    means exactly that after the split.
    """

    interactive: int = 8
    #: Reserved on top of the ceiling: see the module docstring.
    routine: int = 2
    background: int = 2
    linked: int = 3
    total: int | None = None

    @property
    def ceiling(self) -> int:
        """Runs executing at once, across every lane. The only number that bounds the
        host — a lane cap only decides who may hold these slots, never how many exist."""
        return max(1, self.interactive if self.total is None else self.total)

    @property
    def attended_floor(self) -> int:
        """Slots the unattended lanes cannot hold even when both are saturated, and so
        the number of interactive turns that can always start immediately. Derived rather
        than configured: a floor declared separately from the caps that produce it is a
        second source of truth, and it would be the one that was wrong."""
        return max(0, self.ceiling - self.background - self.linked)

    def for_lane(self, lane: Lane) -> int:
        """How many slots this lane may hold at once: of the ceiling's, except for the
        routine lane's own."""
        sizes: dict[Lane, int] = {
            "interactive": self.interactive,
            "routine": self.routine,
            "background": self.background,
            "linked": self.linked,
        }
        slots = max(1, sizes[lane])
        return slots if lane == "routine" else min(self.ceiling, slots)


@dataclass(eq=False)
class _Waiter:
    run_id: str
    lane: Lane
    granted: asyncio.Future[None]


class LaneGate:
    """The slots themselves. A run starts once its lane and the ceiling both have room, so a
    run held up by its own lane never sits on a slot of the ceiling. Two kinds that share a
    lane share its slots; within what fits, the first to arrive goes first.

    While ``strained`` answers yes, unattended runs start one at a time: each can bring a
    virtual machine of its own, whichever model it uses. A parked run holds no slot, so one
    waiting for an answer never holds the next one up."""

    def __init__(
        self, limits: LaneLimits | None = None, *, strained: Callable[[], bool] = lambda: False
    ) -> None:
        self._limits: LaneLimits = limits or LaneLimits()
        self._strained: Callable[[], bool] = strained
        self._used: dict[Lane, int] = dict.fromkeys(LANES, 0)
        self._waiting: list[_Waiter] = []

    @property
    def limits(self) -> LaneLimits:
        return self._limits

    @property
    def in_use(self) -> int:
        """How many slots are held, in every lane."""
        return sum(self._used.values())

    @asynccontextmanager
    async def slot(self, kind: str, *, run_id: str = "") -> AsyncGenerator[None]:
        """Hold a slot for a run of this kind, for the duration of the block. ``run_id`` is
        what :meth:`promote` knows a waiting run by."""
        waiter = _Waiter(run_id, lane_for(kind), asyncio.get_running_loop().create_future())
        self._waiting.append(waiter)
        self.serve()
        try:
            await waiter.granted
        except asyncio.CancelledError:
            if waiter in self._waiting:
                self._waiting.remove(waiter)
            else:
                self._release(waiter.lane)
            raise
        try:
            yield
        finally:
            self._release(waiter.lane)

    def promote(self, run_id: str) -> bool:
        """Move a run still waiting for a slot to the interactive lane. False when it isn't
        waiting."""
        waiter = next((each for each in self._waiting if each.run_id == run_id), None)
        if waiter is None:
            return False
        waiter.lane = "interactive"
        self.serve()
        return True

    def _release(self, lane: Lane) -> None:
        self._used[lane] -= 1
        self.serve()

    def _has_room(self, lane: Lane) -> bool:
        if self._used[lane] >= self._limits.for_lane(lane):
            return False
        unattended = self.in_use - self._used["interactive"]
        if lane != "interactive" and unattended and self._strained():
            return False
        shared = sum(count for each, count in self._used.items() if each != "routine")
        return lane == "routine" or shared < self._limits.ceiling

    def serve(self) -> None:
        """Start every waiting run there is room for."""
        for waiter in list(self._waiting):
            # A cancelled waiter leaves by itself, once its task next runs.
            if not waiter.granted.done() and self._has_room(waiter.lane):
                self._waiting.remove(waiter)
                self._used[waiter.lane] += 1
                waiter.granted.set_result(None)
