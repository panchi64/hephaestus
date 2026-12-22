"""Translate Pydantic AI's native run into our event protocol."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from pydantic_ai import (
    Agent,
    AgentRun,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequestNode,
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ThinkingPartDelta,
    ToolCallPart,
    ToolCallPartDelta,
)
from pydantic_ai.messages import ERROR_OUTCOMES

from core.citations import Citable
from core.diagnostics import is_platform_failure, is_revision
from core.envelopes import result_parts
from core.serde import jsonable
from runs import (
    AnswerDelta,
    CitationAdded,
    PreparingCall,
    Run,
    StepCompleted,
    StepStarted,
    ThinkingDelta,
    ToolCompleted,
    ToolFailed,
    ToolImage,
    ToolPreparing,
    ToolStarted,
)
from services.conversation_view import file_diff, tool_images
from services.subagents.links import agent_of
from tools.emit import RunEventEmitted
from tools.narration import strip_narration

from .emit import (
    ChassisEvent,
    NestedToolFinished,
    NestedToolStarted,
    OverheadMeasured,
    PrefixWatched,
)
from .meta import LoopBreaker

#: Kept short: the full passage is already in the adjacent tool result.
SNIPPET_MAX_CHARS = 400

PREPARING_STEP_CHARS = 256


def _clip(text: str | None) -> str | None:
    if text is None:
        return None
    folded = " ".join(text.split())
    if len(folded) <= SNIPPET_MAX_CHARS:
        return folded or None
    return folded[: SNIPPET_MAX_CHARS - 1] + "…"


def citations_from_tool_result(
    content: object, *, at: datetime | None = None
) -> list[CitationAdded]:
    """Sources a :class:`~core.citations.Citable` result surfaced; folding is the consumer's.

    ``retrieved_at`` defaults to now, and ``at`` lets tests pin it.
    """
    if not isinstance(content, Citable):
        return []
    stamp = at or datetime.now(UTC)
    return [
        CitationAdded(
            key=c.key,
            url=c.url,
            title=c.title,
            kind=c.kind,
            engagement=c.engagement,
            snippet=_clip(c.snippet),
            published=c.published,
            retrieved_at=c.retrieved_at or stamp,
            source_id=c.source_id,
            ref=c.ref,
        )
        for c in content.citations()
    ]


def on_chassis_event(event: object, run: Run) -> bool:
    """Land an event a tool or capability emitted, and say whether it was ours."""
    if isinstance(event, RunEventEmitted | ChassisEvent):
        _ = run.emit(event.body)
        return True
    if isinstance(event, OverheadMeasured):
        run.context_overhead = event.overhead
        return True
    if isinstance(event, PrefixWatched):
        run.prefix_verdict = event.verdict
        return True
    if isinstance(event, NestedToolStarted):
        _ = run.emit(_started_frame(event.part, parent=event.parent_tool_call_id))
        return True
    if isinstance(event, NestedToolFinished):
        call_id, name = event.tool_call_id or "", event.tool_name or ""
        if event.error is not None:
            _ = run.emit(
                ToolFailed(
                    tool_call_id=call_id,
                    name=name,
                    error=event.error,
                    parent_tool_call_id=event.parent_tool_call_id,
                    platform=is_platform_failure(event.error),
                    denied=event.denied,
                )
            )
        else:
            _emit_result(
                run,
                call_id,
                name,
                event.content,
                event.user_content,
                parent=event.parent_tool_call_id,
            )
        return True
    return False


def _started_frame(part: ToolCallPart, *, parent: str | None = None) -> ToolStarted:
    """The ``tool.started`` frame for a direct call or a script's."""
    return ToolStarted(
        tool_call_id=part.tool_call_id,
        name=part.tool_name,
        args=part.args_as_dict(),
        parent_tool_call_id=parent,
    )


def _emit_result(
    run: Run,
    tool_call_id: str,
    name: str,
    content: object,
    user_content: object,
    *,
    parent: str | None = None,
    diff: str | None = None,
) -> None:
    """``tool.completed`` then its sources. ``user_content`` (pixels) rides the same frame
    so images pair with calls; the cold projection pairs them by position."""
    result = jsonable(content)
    _ = run.emit(
        ToolCompleted(
            tool_call_id=tool_call_id,
            name=name,
            result=result,
            result_parts=result_parts(result),
            images=[
                ToolImage(media_type=image.media_type, data=image.data)
                for image in tool_images(user_content)
            ],
            parent_tool_call_id=parent,
            diff=diff,
            agent=agent_of(name, result),
        )
    )
    for citation in citations_from_tool_result(content):
        _ = run.emit(citation)


def _answer(run: Run, text: str) -> None:
    run.step_text_chars += len(text)
    _ = run.emit(AnswerDelta(text=text))


def _thinking(run: Run, text: str) -> None:
    run.step_thinking_chars += len(text)
    _ = run.emit(ThinkingDelta(text=text))


def _settle_step(run: Run) -> None:
    run.step_text_chars = 0
    run.step_thinking_chars = 0
    run.preparing_calls.clear()


def _announce_preparing(run: Run, call: PreparingCall, replaces: str | None = None) -> None:
    call.emitted_chars = call.chars
    call.announced = True
    _ = run.emit(
        ToolPreparing(
            tool_call_id=call.tool_call_id,
            name=call.name,
            args_chars=call.chars,
            replaces=replaces,
        )
    )


def _args_length(args: str | dict[str, object] | None) -> int:
    if args is None:
        return 0
    return len(args) if isinstance(args, str) else len(json.dumps(args))


def _on_tool_call_start(run: Run, index: int, part: ToolCallPart) -> None:
    call = PreparingCall(part.tool_call_id, part.tool_name, _args_length(part.args))
    run.preparing_calls[index] = call
    if call.name and call.tool_call_id:
        _announce_preparing(run, call)


def _on_tool_call_delta(run: Run, index: int, delta: ToolCallPartDelta) -> None:
    call = run.preparing_calls.get(index)
    if call is None:
        call = PreparingCall(delta.tool_call_id or "", "")
        run.preparing_calls[index] = call
    replaces: str | None = None
    if delta.tool_call_id and delta.tool_call_id != call.tool_call_id:
        if call.announced:
            replaces = call.tool_call_id
        call.tool_call_id = delta.tool_call_id
    call.name += delta.tool_name_delta or ""
    call.chars += _args_length(delta.args_delta)
    # The client keys the card by id, so a frame without one would orphan it.
    if not call.name or not call.tool_call_id:
        return
    if replaces is not None:
        _announce_preparing(run, call, replaces)
    elif not call.announced or call.chars - call.emitted_chars >= PREPARING_STEP_CHARS:
        _announce_preparing(run, call)


def _on_model_event(event: object, run: Run, mark_first_token: Callable[[], None]) -> None:
    """``mark_first_token`` fires on any output, reasoning and tool calls included, or
    latency and decode-rate figures would be skewed. It counts once."""
    if isinstance(event, PartStartEvent | PartDeltaEvent):
        mark_first_token()
    if isinstance(event, PartStartEvent):
        part = event.part
        if isinstance(part, TextPart) and part.content:
            _answer(run, part.content)
        elif isinstance(part, ThinkingPart) and part.content:
            _thinking(run, part.content)
        elif isinstance(part, ToolCallPart):
            _on_tool_call_start(run, event.index, part)
    elif isinstance(event, PartDeltaEvent):
        delta = event.delta
        if isinstance(delta, TextPartDelta) and delta.content_delta:
            _answer(run, delta.content_delta)
        elif isinstance(delta, ThinkingPartDelta) and delta.content_delta:
            _thinking(run, delta.content_delta)
        elif isinstance(delta, ToolCallPartDelta):
            _on_tool_call_delta(run, event.index, delta)


def on_tool_event(
    event: object, run: Run, announced: set[str] | None, loop_breaker: LoopBreaker | None
) -> None:
    if isinstance(event, FunctionToolCallEvent):
        part = event.part
        # Idempotent per run: an approval-deferred call re-fires its call event on resume.
        if announced is not None and part.tool_call_id in announced:
            return
        if announced is not None:
            announced.add(part.tool_call_id)
        # After the dedupe, so a re-fired deferred call isn't counted twice. Narration is
        # stripped: reworded each time, it would make every repeat look novel.
        if loop_breaker is not None:
            loop_breaker.check(
                part.tool_name, strip_narration(part.args_as_dict()), part.tool_call_id
            )
        _ = run.emit(_started_frame(part))
    elif isinstance(event, FunctionToolResultEvent):
        part = event.part
        if loop_breaker is not None:
            # A repeat is a loop only if its result, errors included, stops changing.
            loop_breaker.observe(part.tool_call_id, part.content)
        if part.outcome in ERROR_OUTCOMES or part.outcome == "denied":
            error = part.model_response_str(wrap_if_error=False)
            _ = run.emit(
                ToolFailed(
                    tool_call_id=part.tool_call_id,
                    name=part.tool_name,
                    error=error,
                    platform=is_platform_failure(error),
                    denied=part.outcome == "denied",
                    revised=part.outcome == "denied" and is_revision(error),
                )
            )
        else:
            _emit_result(
                run,
                part.tool_call_id,
                part.tool_name,
                part.content,
                getattr(event, "content", None),
                diff=file_diff(part),
            )


class _Streaming(Protocol):
    @property
    def response(self) -> ModelResponse: ...


@dataclass
class InFlightResponse:
    """The response being streamed, which the history holds only once its step ends. Read
    synchronously, by a stop landing while the turn's task is suspended."""

    stream: _Streaming | None = None

    def read(self) -> ModelResponse | None:
        """The response so far, or None between model requests."""
        return self.stream.response if self.stream is not None else None


async def stream_agent_run[DepsT](
    agent_run: AgentRun[DepsT, object],
    run: Run,
    *,
    announced: set[str] | None = None,
    loop_breaker: LoopBreaker | None = None,
    on_step: Callable[[list[ModelMessage]], None] | None = None,
    on_request_node: Callable[[ModelRequestNode[DepsT, object]], Awaitable[None]] | None = None,
    first_event_bounded: bool = False,
    in_flight: InFlightResponse | None = None,
) -> None:
    """Iterate the AgentRun's graph nodes, emitting our events as they happen.

    ``announced`` spans a turn-chain so a deferred call is announced once. ``loop_breaker``
    raises :class:`LoopDetected`. ``on_step`` gets the history after each response.
    ``on_request_node`` runs before a request streams, while its parts can be amended.
    ``first_event_bounded`` means requests carry ``first_event_timeout``. ``in_flight`` holds
    each response while it streams.
    """
    in_flight = in_flight or InFlightResponse()
    step = 0
    timer = run.timer
    async for node in agent_run:
        if Agent.is_model_request_node(node):
            if on_request_node is not None:
                await on_request_node(node)
            step += 1
            _settle_step(run)
            _ = run.emit(StepStarted(index=step))
            # A cold local model reads the prompt for minutes. Keep the watchdog off only if
            # the request has its own first-event bound to stop a dead server.
            waiting = AsyncExitStack()
            if first_event_bounded:
                await waiting.enter_async_context(run.keepalive())
            try:
                with timer.model_request() as mark_first_token:
                    async with node.stream(agent_run.ctx) as stream:
                        in_flight.stream = stream
                        async for event in stream:
                            if on_chassis_event(event, run):
                                continue
                            if isinstance(event, PartStartEvent | PartDeltaEvent):
                                await waiting.aclose()
                            _on_model_event(event, run, mark_first_token)
            finally:
                in_flight.stream = None
                await waiting.aclose()
            _settle_step(run)
            _ = run.emit(StepCompleted(index=step))
            # `on_step` needs the overhead events that `on_chassis_event` has landed by now.
            if on_step is not None:
                on_step(agent_run.ctx.state.message_history)
        elif Agent.is_call_tools_node(node):
            # Timed as a batch: calls run concurrently, so summing would exceed elapsed time.
            with timer.tool_calls():
                async with node.stream(agent_run.ctx) as stream:
                    async for event in stream:
                        if not on_chassis_event(event, run):
                            on_tool_event(event, run, announced, loop_breaker)
