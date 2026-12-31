"""Reshaping a message list before a model or the store gets it, and reading facts off one.

Each function encodes how the library or a provider treats a history, and needs no Run or
store. Every one returns new objects: the store's in-memory tree hands out its messages by
reference, so mutating one would corrupt the durable history of every later read.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from pydantic_ai import (
    InstructionBaselinePart,
    InstructionDeltaPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelSettingsDeltaPart,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.messages import (
    CapabilityPart,
    ModelRequestPart,
    ModelResponsePart,
    NativeToolCallPart,
    NativeToolReturnPart,
    NativeToolSearchReturnPart,
    StatePart,
    ToolAvailabilityDeltaPart,
    ToolSearchReturnPart,
)

from core.diagnostics import render_tool_error
from core.parts import REREAD_CONTEXT, is_message
from services.chassis_tail import merge_requests, parts_from, with_tail

#: Parts Pydantic AI adds to an outgoing request after the capability hooks have read it:
#: the instruction window's baseline, and the instruction, effort and tool changes.
RECORDED_ON_SEND = (
    InstructionBaselinePart,
    InstructionDeltaPart,
    ModelSettingsDeltaPart,
    ToolAvailabilityDeltaPart,
)


def drop_dangling_tool_calls(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Strip the final response's tool calls, and the response if nothing else remains.

    Providers answer 400 to a call with no result after it, which would break every later
    turn in the thread."""
    if not messages or not isinstance(messages[-1], ModelResponse):
        return messages
    last = messages[-1]
    kept = [p for p in last.parts if not isinstance(p, ToolCallPart)]
    if len(kept) == len(last.parts):
        return messages
    if kept:
        return [*messages[:-1], replace(last, parts=kept)]
    return messages[:-1]


#: Providers (``provider_name``) that verify a signature on the reasoning sent back to them.
SIGNED_REASONING = frozenset({"anthropic"})


def stopped_history(
    messages: list[ModelMessage], in_flight: ModelResponse | None
) -> list[ModelMessage]:
    """``messages`` as a stopped turn records them, ending on what can be replayed of the
    response that was cut off: ``in_flight`` while it streams, or the ``interrupted`` tail
    the library commits once an error has unwound the stream."""
    tail = messages[-1] if messages else None
    if not isinstance(tail, ModelResponse):
        settled, partial = messages, in_flight
    elif tail.state == "interrupted":
        settled, partial = messages[:-1], tail
    else:
        return messages
    kept = _replayable(partial) if partial is not None else None
    return [*settled, kept] if kept is not None else settled


def _replayable(partial: ModelResponse) -> ModelResponse | None:
    """What of a cut-off response a provider takes back, or None when that is nothing.

    Every tool call goes, finished arguments or not: none was run, and an answer from
    :func:`close_tool_calls` would say it may have been. It ends on text because providers
    reject reasoning that nothing follows."""
    returned = {p.tool_call_id for p in partial.parts if isinstance(p, NativeToolReturnPart)}

    def replays(part: ModelResponsePart) -> bool:
        if isinstance(part, TextPart):
            return bool(part.content.strip())
        if isinstance(part, ThinkingPart):
            provider = part.provider_name or partial.provider_name
            return bool(part.signature) or provider not in SIGNED_REASONING
        if isinstance(part, NativeToolCallPart):
            return part.tool_call_id in returned
        return not isinstance(part, ToolCallPart)

    kept = [part for part in partial.parts if replays(part)]
    while kept and not isinstance(kept[-1], TextPart):
        _ = kept.pop()
    return replace(partial, parts=kept, state="interrupted") if kept else None


#: What a stopped turn's call that never reported back returns, so the next turn checks
#: before redoing it. Field: ``{stopped_by}`` (``runs.stop.describe_stop``).
UNFINISHED_CALL = render_tool_error(
    "stopped by {stopped_by} before this call reported back",
    cause="it may or may not have taken effect",
    hints=["look before doing it again"],
)


@dataclass(frozen=True, slots=True)
class CallOutcome:
    """How a stopped turn's call ended: what it returned or failed with, and which."""

    content: object
    outcome: Literal["success", "failed", "denied"] = "success"


def close_tool_calls(
    messages: list[ModelMessage], outcomes: Mapping[str, CallOutcome], *, stopped_by: str
) -> list[ModelMessage]:
    """Answer the last response's open tool calls from ``outcomes`` (by ``tool_call_id``),
    as failed with :data:`UNFINISHED_CALL` for any it lacks, for a turn ``stopped_by`` cut
    short mid-batch.

    The history may end on the response itself, or on the library's interrupted request
    holding only the calls that finished. Either way a call left open would otherwise be
    answered on replay with the library's "interrupted before a result was produced",
    which a model reads as "nothing happened" and redoes, even when the write landed."""
    if messages and isinstance(messages[-1], ModelResponse):
        response, answered = messages[-1], None
    elif (
        len(messages) >= 2
        and isinstance(messages[-1], ModelRequest)
        and isinstance(messages[-2], ModelResponse)
    ):
        response, answered = messages[-2], messages[-1]
    else:
        return messages
    unfinished = CallOutcome(UNFINISHED_CALL.format(stopped_by=stopped_by), "failed")
    parts: Sequence[ModelRequestPart] = answered.parts if answered is not None else ()
    done = {p.tool_call_id for p in parts if isinstance(p, ToolReturnPart)}
    returns: list[ModelRequestPart] = [
        ToolReturnPart(
            tool_name=call.tool_name,
            content=ended.content,
            tool_call_id=call.tool_call_id,
            outcome=ended.outcome,
        )
        for call in response.parts
        if isinstance(call, ToolCallPart) and call.tool_call_id not in done
        for ended in (outcomes.get(call.tool_call_id, unfinished),)
    ]
    if not returns:
        return messages
    if answered is None:
        return [*messages, ModelRequest(parts=returns)]
    return [*messages[:-1], replace(answered, parts=[*answered.parts, *returns])]


@dataclass(frozen=True, slots=True)
class CutResponse:
    """What is left of a history once the response the output limit cut off is taken out."""

    settled: list[ModelMessage]
    #: The whole response when none of its calls finished; None when it stays with those that did.
    dropped: ModelResponse | None
    unfinished: list[ToolCallPart]


def without_cut_response(
    messages: list[ModelMessage], outcomes: Mapping[str, CallOutcome]
) -> CutResponse | None:
    """``messages`` with the last response reduced to the calls in ``outcomes``, or gone when
    there are none. None when the history holds no response.

    A cut call that asks for approval is found only after the response's other calls ran, so
    those keep their results. The history may end on the request the library was filling."""
    index = next(
        (i for i in reversed(range(len(messages))) if isinstance(messages[i], ModelResponse)), None
    )
    response = messages[index] if index is not None else None
    if not isinstance(response, ModelResponse):
        return None
    before = messages[:index]
    calls = [part for part in response.parts if isinstance(part, ToolCallPart)]
    unfinished = [call for call in calls if call.tool_call_id not in outcomes]
    if len(unfinished) == len(calls):
        return CutResponse(before, response, unfinished)
    kept = replace(response, parts=[part for part in response.parts if part not in unfinished])
    closed = close_tool_calls([*before, kept], outcomes, stopped_by="the output limit")
    return CutResponse(closed, None, unfinished)


def with_turn_context(
    messages: list[ModelMessage], context: Sequence[CapabilityPart]
) -> list[ModelMessage]:
    """Replace the trailing request's per-turn context with ``context`` — the *model's
    view only*, for a regenerate, whose stored prompt still carries the context it was
    first sent with. The swap never reaches the durable history.

    Per-turn context is what a turn reads afresh (``core.parts.REREAD_CONTEXT``), or, in a
    request stored before typed context, the chassis tail of its prompt
    (``services/chassis_tail``). The attachment and ``@`` listings and what started the
    turn (``core.parts.TurnOrigin``) are facts of that turn and stay. State recorded on it
    goes too: the library states the current value against the history before it.

    The request is always a copy: the library records its parts on it as it sends, and
    the store's in-memory tree must not pick them up."""
    if not messages or not isinstance(last := messages[-1], ModelRequest):
        return messages
    stale = (*REREAD_CONTEXT, StatePart)
    kept = [p for p in with_tail(last, []).parts if not isinstance(p, stale)]
    return [*messages[:-1], replace(last, parts=[*kept, *context])]


def merge_consecutive_requests(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Collapse adjacent ``ModelRequest``s before :class:`TurnStart` is measured against the
    list.

    The library merges them while preparing a request, so ``all_messages()`` would come back
    shorter than the history it was given and the boundary would drop the operator's own
    message. A checkpoint followed by a prompt, and :func:`split_injected_requests`' output,
    both replay as adjacent requests.

    ``AgentRunResult.new_messages()`` can't stand in for the boundary: a turn can span
    several agent runs, and the flush and park paths have no result to ask."""
    out: list[ModelMessage] = []
    for message in messages:
        if isinstance(message, ModelRequest) and out and isinstance(out[-1], ModelRequest):
            out[-1] = merge_requests(out[-1], message)
            continue
        out.append(message)
    return out


@dataclass
class TurnStart:
    """Where *this turn's own* content begins in the replayed history.

    A message index plus how many of that message's leading parts belong to the history
    (:func:`history_part_count`): an overflow fold puts a checkpoint in front of the prompt,
    and the two requests merge into one message. Parts are counted from the front because the
    library and steering both append; system parts are left out because the library prepends
    them. ``history_parts`` is zero for a turn that never folded. Mutable, because an in-turn
    fold moves it and every reader holds this one object.

    ``prompt_message_id`` is the store's id for the prompt the turn wrote down as it started,
    or for the request a regenerate re-answers: the first message :meth:`slice` yields is
    then already persisted (:func:`split_recorded_opening`). ``None`` for a turn with nowhere
    to persist.
    """

    index: int = 0
    history_parts: int = 0
    prompt_message_id: str | None = None

    def slice(self, messages: list[ModelMessage]) -> list[ModelMessage]:
        """``messages`` from this boundary on — the turn's own messages, with anything in
        the boundary message that belongs to the history in front of the turn removed."""
        turn = messages[self.index :]
        if not self.history_parts or not turn or not isinstance(turn[0], ModelRequest):
            return turn
        parts = turn[0].parts
        start, counted = 0, 0
        while start < len(parts) and counted < self.history_parts:
            counted += history_part_count(parts[start : start + 1])
            start += 1
        opening = parts_from(turn[0], start)
        return [opening, *turn[1:]] if opening.parts else turn[1:]


def history_part_count(parts: Sequence[object]) -> int:
    """How many of ``parts`` :attr:`TurnStart.history_parts` counts: all but system parts."""
    return sum(1 for p in parts if not isinstance(p, SystemPromptPart))


def split_recorded_opening(
    turn: list[ModelMessage],
) -> tuple[ModelRequest | None, list[ModelMessage]]:
    """``turn`` — a :meth:`TurnStart.slice` — split around its opening request, which the
    store already holds from the moment the turn began: that prompt as sent, to write back
    over the stored one, and the messages to record after it.

    The sent prompt can differ from the stored one: a regenerate swaps its context
    (:func:`with_turn_context`), and the library records parts on it as it sends
    (:data:`RECORDED_ON_SEND`; without them the next turn finds no instruction baseline
    and rewrites the cached head). Steering queued before the model's first request
    (`drive_turn`'s ``_inject_queued``) also lands on it; from the first steering message
    on, the parts are recorded as requests in their sent order, so replay merges them back
    byte for byte."""
    if not turn:
        return None, turn
    opening, rest = turn[0], turn[1:]
    if not isinstance(opening, ModelRequest):
        return None, rest
    # What the turn opens on: the operator's words, or the part a woken turn opens on.
    prompt_at = next((i for i, p in enumerate(opening.parts) if is_message(p)), None)
    if prompt_at is None:
        return None, rest
    sent = parts_from(opening, prompt_at)
    after: list[ModelRequestPart] = [
        p
        for p in sent.parts[1:]
        if isinstance(p, (UserPromptPart, CapabilityPart, *RECORDED_ON_SEND))
    ]
    steering_at = next((i for i, p in enumerate(after) if is_message(p)), len(after))
    prompt = replace(sent, parts=[sent.parts[0], *after[:steering_at]])
    return prompt, [*_in_sent_order(after[steering_at:]), *rest]


def split_injected_requests(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Give each mid-run injected operator message its own persisted request.

    Mid-run steering appends ``UserPromptPart``s onto the tool-return request the
    model was about to receive (`drive_turn`'s ``_inject_queued``). Persisting that
    merged request as-is would bury the operator's message inside a tool exchange —
    no tree node of its own, so no user bubble, no edit/regenerate anchor. Split it in
    sent order (:func:`_in_sent_order`), so replay re-merges it byte for byte."""
    out: list[ModelMessage] = []
    for message in messages:
        if not isinstance(message, ModelRequest):
            out.append(message)
            continue
        has_user = any(is_message(p) for p in message.parts)
        has_return = any(isinstance(p, ToolReturnPart) for p in message.parts)
        if not has_user or not has_return:
            out.append(message)
            continue
        first, *later = _in_sent_order(message.parts)
        out.extend([replace(message, parts=first.parts), *later])
    return out


def _in_sent_order(parts: Sequence[ModelRequestPart]) -> list[ModelRequest]:
    """``parts`` as requests that merge back to them: each message alone, other runs
    together."""
    out: list[ModelRequest] = []
    pending: list[ModelRequestPart] = []
    for part in parts:
        if not is_message(part):
            pending.append(part)
            continue
        if pending:
            out.append(ModelRequest(parts=pending))
            pending = []
        out.append(ModelRequest(parts=[part]))
    if pending:
        out.append(ModelRequest(parts=pending))
    return out


def revealed_tools(messages: Sequence[ModelMessage]) -> tuple[str, ...]:
    """Every tool the model was shown across ``messages``, in first-appearance order.

    Read off the messages because Pydantic AI re-derives the revealed set from them on every
    request: a tool stays loaded only while the messages that loaded it are replayed. A
    reveal is a local or native search return, or the availability delta that carries it
    across a fold. The order is stable so the provider's cached tool array is too. Names are
    not checked against a catalog: the library drops one it has no definition for."""
    names: dict[str, None] = {}
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolAvailabilityDeltaPart):
                names.update(dict.fromkeys(part.tools_added))
            elif isinstance(part, ToolSearchReturnPart | NativeToolSearchReturnPart):
                names.update(dict.fromkeys(match["name"] for match in part.discovered_tools))
    return tuple(names)
