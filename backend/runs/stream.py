"""The per-run event stream: in-memory buffer and broker.

One :class:`RunStream` per Run owns the sequence-numbered event buffer and the live
subscribers. The buffer keeps every event in ``seq`` order for the run's lifetime so a
reconnecting client can replay what it missed; each emit also fans out to every
subscriber (``core/broadcast.py``).

The buffer dies with the process. A run parked on the operator is the exception: it is
rebuilt with a stream seeded past its last id and the events it waits on replayed
(``RunRegistry.restore_parked``).

A consumer that stops draining is dropped, and can reconnect with ``Last-Event-ID`` and
replay the gap, so nothing is lost.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable

from core.broadcast import SUBSCRIBER_QUEUE_MAX, Broadcast
from core.callbacks import Callbacks
from core.shutdown import is_shutting_down

from .events import (
    AnswerDelta,
    Event,
    EventBody,
    RunMetrics,
    ThinkingDelta,
    ToolPreparing,
    ToolStarted,
    now_utc,
)


def drop_superseded(events: list[Event]) -> list[Event]:
    """Leave out the frames a later one in ``events`` makes moot: every ``run.metrics`` but
    the last, and a call's argument-size ticks once it has a newer tick or has started.

    A call's first tick always stays, since it fixes where the call sits in the turn.
    """
    announced: set[str] = set()
    # Where each call was last heard of, and where the last metrics are.
    newest: dict[str, int] = {}
    metrics_at = -1
    for at, event in enumerate(events):
        body = event.body
        if isinstance(body, ToolPreparing | ToolStarted):
            newest[body.tool_call_id] = at
        elif isinstance(body, RunMetrics):
            metrics_at = at
    out: list[Event] = []
    for at, event in enumerate(events):
        body = event.body
        if isinstance(body, RunMetrics) and at != metrics_at:
            continue
        if isinstance(body, ToolPreparing):
            if body.tool_call_id in announced and at != newest[body.tool_call_id]:
                continue
            announced.add(body.tool_call_id)
        out.append(event)
    return out


def coalesce_deltas(events: list[Event]) -> list[Event]:
    """Merge each run of adjacent same-type text deltas into one event at the run's last seq.

    A long run's backlog is mostly deltas, each folded separately by a reattaching client.
    Keeping the last seq keeps ``Last-Event-ID`` resumption exact.
    """
    out: list[Event] = []
    # Joined once per run of deltas: concatenating per delta is quadratic in a long answer.
    kind: type[AnswerDelta] | type[ThinkingDelta] | None = None
    parts: list[str] = []
    last: Event | None = None

    def close_run() -> None:
        if kind is None or last is None:
            return
        body = last.body if len(parts) == 1 else kind(text="".join(parts))
        out.append(Event(seq=last.seq, ts=last.ts, body=body))

    for event in events:
        body = event.body
        if isinstance(body, AnswerDelta | ThinkingDelta):
            if type(body) is not kind:
                close_run()
                kind, parts = type(body), []
            parts.append(body.text)
            last = event
            continue
        close_run()
        kind, parts, last = None, [], None
        out.append(event)
    close_run()
    return out


class RunStream:
    def __init__(self, last_seq: int = 0) -> None:
        """``last_seq`` seeds the counter for a stream rebuilt after a restart, so its new
        events number above anything a reconnecting client may already have seen."""
        self._buffer: list[Event] = []
        self._seq: int = last_seq
        self._feed: Broadcast[Event] = Broadcast(queue_max=SUBSCRIBER_QUEUE_MAX)
        # The subscribers that are the operator looking at the run, not a client tailing it.
        self._watchers: int = 0
        self._unwatched: Callbacks[()] = Callbacks("run stream unwatched")

    @property
    def last_seq(self) -> int:
        return self._seq

    @property
    def closed(self) -> bool:
        return self._feed.closed

    @property
    def subscriber_count(self) -> int:
        """Live subscribers attached now, watching or not."""
        return self._feed.subscriber_count

    @property
    def watcher_count(self) -> int:
        """Watching subscribers attached now, for the terminal "was anyone watching" check
        (``RunRegistry``'s ``on_terminal`` hook). Read before ``close()``: each subscriber's
        generator removes itself only after waking to the sentinel, so a later count races
        that cleanup."""
        return self._watchers

    def when_unwatched(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` once, the next time the last watcher detaches from the open
        stream. A close or an app shutdown emptying it never counts, and drops the callback."""
        self._unwatched.add(callback)

    def _watch(self) -> None:
        self._watchers += 1

    def _unwatch(self) -> None:
        self._watchers -= 1
        if self._watchers or self.closed or is_shutting_down():
            return
        self._unwatched.fire_once()

    def emit(self, body: EventBody) -> Event:
        """Stamp, buffer, and fan out an event. Synchronous and atomic."""
        if self.closed:
            raise RuntimeError("emit on a closed RunStream")
        self._seq += 1
        event = Event(seq=self._seq, ts=now_utc(), body=body)
        self._buffer.append(event)
        self._feed.publish(event)
        return event

    def replay(self, after_seq: int = 0) -> list[Event]:
        """Buffered events with ``seq > after_seq`` (all of them if 0)."""
        if not self._buffer:
            return []
        # ``emit`` alone appends, one seq at a time, so a seq is an offset from the first.
        return self._buffer[max(0, after_seq - self._buffer[0].seq + 1) :]

    def subscribe(self, after_seq: int = 0, *, watching: bool = True) -> AsyncGenerator[Event]:
        """Replay missed events (``seq > after_seq``, thinned by :func:`drop_superseded` and
        :func:`coalesce_deltas`) then stream live ones, one frame per event.

        Ends when the stream is closed (the run reached a terminal state) or the app
        begins shutting down — a run parked on an approval has no terminal state coming,
        and its open stream would otherwise keep the server from stopping.
        Subscribing to an already-closed stream replays the backlog and stops —
        so a client reconnecting after the run ended still gets the full record.
        ``watching`` is false for a client that tails the run without being the operator
        in front of it, so it never counts toward ``watcher_count``.
        """
        return self._feed.subscribe(
            lambda: coalesce_deltas(drop_superseded(self.replay(after_seq))),
            on_attach=self._watch if watching else None,
            on_detach=self._unwatch if watching else None,
        )

    def close(self) -> None:
        """Mark terminal and signal every live subscriber to finish."""
        if self.closed:
            return
        self._unwatched.clear()
        self._feed.close()
