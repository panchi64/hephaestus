"""Whether this computer is strained, whichever servers its work uses."""

from __future__ import annotations

from collections import deque
from typing import Literal

from core.host_load import HostReading

type Strain = Literal["memory", "cpu"]

#: Swap growing by this much within the window, under a memory warning, is strain. A warning
#: alone is not: a computer with a large model loaded can sit at one all day.
SWAP_GROWTH_BYTES = 64 * 1024 * 1024
SWAP_WINDOW_S = 10.0
LOAD_PER_CORE = 1.5
LOAD_FOR_S = 30.0
#: How long the readings must be calm before the strain is over.
CALM_FOR_S = 10.0


class HostWatch:
    """Turns readings into strain. Times are monotonic seconds."""

    def __init__(self) -> None:
        self._swap: deque[tuple[float, int]] = deque()
        self._loaded_since: float | None = None
        self._strain: Strain | None = None
        self._last_strained: float = 0.0

    @property
    def strain(self) -> Strain | None:
        return self._strain

    def see(self, reading: HostReading, now: float) -> None:
        found = self._read(reading, now)
        if found is not None:
            self._strain = found
            self._last_strained = now
        elif self._strain is not None and now - self._last_strained >= CALM_FOR_S:
            self._strain = None

    def _read(self, reading: HostReading, now: float) -> Strain | None:
        swapping = self._swap_grows(reading.swap_used, now)
        if reading.memory == "critical" or (reading.memory == "warning" and swapping):
            return "memory"
        if reading.load_per_core is None or reading.load_per_core <= LOAD_PER_CORE:
            self._loaded_since = None
        elif self._loaded_since is None:
            self._loaded_since = now
        elif now - self._loaded_since >= LOAD_FOR_S:
            return "cpu"
        return None

    def _swap_grows(self, used: int | None, now: float) -> bool:
        if used is None:
            return False
        self._swap.append((now, used))
        while now - self._swap[0][0] > SWAP_WINDOW_S:
            _ = self._swap.popleft()
        return used - self._swap[0][1] >= SWAP_GROWTH_BYTES
