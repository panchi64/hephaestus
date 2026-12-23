"""Who stopped each spawned agent, and who last asked for the agents below a thread to stop.

Private (the underscore keeps manifest discovery from taking it for a feature). In memory:
an agent stopped by an earlier process is still ``cancelled`` on its row, without a name.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from core.bounded import BoundedDict
from runs.stop import StopCause

#: How many stopped threads are remembered, with who stopped each.
_STOPS_CACHED = 512


@dataclass(frozen=True)
class _Stop:
    #: Who stopped the thread's own agent; None when only the agents below it were stopped.
    cause: StopCause | None
    #: Who last asked for a stop reaching the agents below, and when by monotonic clock; None
    #: for a stop known only from a run's end.
    asked: tuple[StopCause, float] | None = None


class StopRecord:
    """The stops this process saw, by thread."""

    def __init__(self) -> None:
        self._stops: BoundedDict[str, _Stop] = BoundedDict(_STOPS_CACHED)

    def note(self, conversation_id: str, cause: StopCause) -> None:
        """Remember who is stopping this thread's agent and every agent below it."""
        self._stops[conversation_id] = _Stop(cause, (cause, time.monotonic()))

    def note_below(self, conversation_id: str, cause: StopCause) -> None:
        """Remember who is stopping only the agents below this thread."""
        asked = (cause, time.monotonic())
        self._stops[conversation_id] = _Stop(self.cause(conversation_id), asked)

    def note_settled(self, conversation_id: str, cause: StopCause) -> None:
        """Remember who stopped an agent whose stop has settled, keeping when it was asked for."""
        # A new time would also catch agents launched since, after the operator took this one
        # up again.
        known = self._stops.get(conversation_id)
        self._stops[conversation_id] = _Stop(cause, known.asked if known is not None else None)

    def cause(self, conversation_id: str) -> StopCause | None:
        """Who stopped the agent in this thread, when this process saw it happen."""
        stop = self._stops.get(conversation_id)
        return stop.cause if stop is not None else None

    def since(self, conversation_id: str, since: float) -> StopCause | None:
        """Who asked for a stop reaching below this thread at or after ``since``, monotonic."""
        stop = self._stops.get(conversation_id)
        if stop is None or stop.asked is None:
            return None
        cause, at = stop.asked
        return cause if at >= since else None
