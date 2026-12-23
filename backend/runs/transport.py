"""Pillar I/II — SSE transport: turn a Run's event stream into an HTTP response.

The only transport in v1 (SSE for server→client, POST for control). Disconnect
is safe — the generator just unsubscribes; the Run keeps executing and is fully
replayable on reconnect via ``Last-Event-ID``.

The pump itself — bounded relay queue, keepalive comments, clean cancellation — is
``core.sse``, shared with the notification feed. What belongs here is the one thing
specific to a run: which stream to subscribe to, and that an ``Event`` already knows how
to render itself as a frame.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable

from fastapi.responses import StreamingResponse

from core.sse import parse_last_event_id, sse_stream

from .events import Event
from .run import Run

__all__ = ["parse_last_event_id", "sse_response"]


def sse_response(
    run: Run,
    after_seq: int = 0,
    *,
    watching: bool = True,
    guard: Callable[[AsyncIterator[Event]], AsyncIterator[Event]] | None = None,
) -> StreamingResponse:
    """The run's events as SSE. ``guard`` relays them, and may end the stream early when
    the client loses access."""

    def events() -> AsyncIterator[Event]:
        source = run.stream.subscribe(after_seq, watching=watching)
        return source if guard is None else guard(source)

    return sse_stream(events, lambda event: event.sse())
