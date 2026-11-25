"""A stored chassis tail stays attached to the prompt it was sent with through merges and
slices, a regenerate replaces it with typed context, and no reader takes it for the
operator's words."""

from __future__ import annotations

from dataclasses import replace

from pydantic_ai import InstructionBaselinePart, ModelMessage, ModelRequest, UserPromptPart

from agent.history import (
    TurnStart,
    merge_consecutive_requests,
    split_recorded_opening,
    with_turn_context,
)
from agent.title import last_user_text
from agent.work_summary import work_transcript
from core.parts import attached, subagent_report, turn_context, turn_origin
from services.chassis_tail import operator_content, prompt_index

from .legacy_history import tail_stamp

_CHECKPOINT = UserPromptPart(content="[checkpoint] earlier work, summarized")


def _prompt(*tail: str) -> ModelRequest:
    part = UserPromptPart(content=["fix the parser", *tail])
    return ModelRequest(parts=[part], metadata=tail_stamp([part], len(tail)))


def _user_parts(request: ModelRequest) -> list[UserPromptPart]:
    return [p for p in request.parts if isinstance(p, UserPromptPart)]


def test_a_merge_behind_a_checkpoint_keeps_the_tail_on_the_prompt():
    merged = merge_consecutive_requests(
        [ModelRequest(parts=[_CHECKPOINT]), _prompt("<tasks>open: 1</tasks>")]
    )
    assert len(merged) == 1
    request = merged[0]
    assert isinstance(request, ModelRequest)
    checkpoint, prompt = _user_parts(request)
    assert operator_content(request, checkpoint) == checkpoint.content
    assert operator_content(request, prompt) == ["fix the parser"]
    assert last_user_text(merged) == "[checkpoint] earlier work, summarized fix the parser"


def test_a_sliced_boundary_keeps_the_tail_on_the_prompt():
    merged = merge_consecutive_requests(
        [ModelRequest(parts=[_CHECKPOINT]), _prompt("<tasks>open: 1</tasks>")]
    )
    (request,) = TurnStart(index=0, history_parts=1).slice(merged)
    assert isinstance(request, ModelRequest)
    (prompt,) = _user_parts(request)
    assert operator_content(request, prompt) == ["fix the parser"]


def test_parts_the_library_appends_after_a_fold_stay_with_the_turn():
    merged = merge_consecutive_requests([ModelRequest(parts=[_CHECKPOINT]), _prompt()])
    request = merged[0]
    assert isinstance(request, ModelRequest)
    baseline = InstructionBaselinePart(instructions=[])
    sent: list[ModelMessage] = [replace(request, parts=[*request.parts, baseline])]
    opening, rest = split_recorded_opening(TurnStart(index=0, history_parts=1).slice(sent))
    assert opening is not None and opening.parts[1:] == [baseline] and rest == []


def test_a_regenerate_replaces_a_stored_tail_behind_a_checkpoint_with_parts():
    history = merge_consecutive_requests(
        [ModelRequest(parts=[_CHECKPOINT]), _prompt("STOP NOTICE", "<tasks>open: 1</tasks>")]
    )
    fresh = turn_context("tasks", "open: 2")
    (request,) = with_turn_context(history, [fresh])
    assert isinstance(request, ModelRequest)
    checkpoint, prompt = _user_parts(request)
    assert checkpoint.content == _CHECKPOINT.content
    assert prompt.content == ["fix the parser"]
    assert request.parts[-1] is fresh


def test_a_regenerate_with_no_fresh_context_still_drops_the_old_tail():
    (request,) = with_turn_context([_prompt("STOP NOTICE")], [])
    assert isinstance(request, ModelRequest)
    (prompt,) = _user_parts(request)
    assert prompt.content == ["fix the parser"]


def test_a_regenerate_replaces_typed_context_and_keeps_the_listings():
    listing = attached("attachments", "- a.pdf → /home/agent/session/a.pdf")
    stored = ModelRequest(
        parts=[UserPromptPart(content="fix it"), listing, turn_context("tasks", "open: 1")]
    )
    fresh = turn_context("tasks", "open: 2")
    (request,) = with_turn_context([stored], [fresh])
    assert isinstance(request, ModelRequest)
    assert request.parts[1:] == [listing, fresh]
    assert stored.parts[2] != fresh, "the stored request is never changed"


def test_a_regenerate_keeps_what_started_the_turn():
    origin = turn_origin("routine", "The operator's routine 'Inbox' started this turn.")
    stored = ModelRequest(
        parts=[UserPromptPart(content="Summarize my inbox."), origin, turn_context("tasks", "a")]
    )
    fresh = turn_context("tasks", "b")
    (request,) = with_turn_context([stored], [fresh])
    assert isinstance(request, ModelRequest)
    assert request.parts[1:] == [origin, fresh]


def test_the_prompt_of_a_turn_a_report_opened_is_the_report():
    report = subagent_report("fixer", "`fixer`: done.")
    request = ModelRequest(parts=[_CHECKPOINT, report, turn_context("tasks", "a")])
    assert prompt_index(request) == 1
    assert prompt_index(ModelRequest(parts=[turn_context("tasks", "a")])) is None


def test_the_work_summary_shows_only_the_operators_words():
    transcript = work_transcript([_prompt("<tasks>open: 1</tasks>")])
    assert "fix the parser" in transcript
    assert "open: 1" not in transcript
