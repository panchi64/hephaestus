"""What waits in a model server's line: the endpoints, and the places runs hold on them."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from typing import Protocol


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
        """The run is at ``position``. ``can_pause``: it could go now if unattended work
        were asked to step aside."""
        ...

    def resumed(self) -> None:
        """The run has the place it gave up back."""
        ...


@dataclass(eq=False)
class Place:
    """One claim on a server: a run's, for its turn, or a one-off request's."""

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
    #: Another run has had the place since then, and may have taken the prompt cache.
    interrupted: bool = False

    granted: asyncio.Future[None] | None = None
    waiting_since: float = 0.0
    #: The ``(position, can_pause)`` last told to the listener.
    told: tuple[int, bool] | None = None

    #: The one-off request borrowing this place, and the place a one-off borrows.
    guest: Place | None = None
    host: Place | None = None
    #: Set while no guest has the place.
    free: asyncio.Event = field(default_factory=asyncio.Event)
    #: Requests of this run waiting for its guest, or for the server to have less to do.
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
