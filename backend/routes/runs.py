"""Substrate HTTP surface: observe, stream, and cancel a Run.

Creating a Run is a feature concern (the chat and agent routes call
``deps.registry(request).submit(...)``), not here.
"""

from __future__ import annotations

import logging
from datetime import datetime
from functools import partial
from typing import Annotated, Literal, NoReturn

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from pydantic_ai import ToolApproved, ToolDenied

from agent import AwaitingKind, ParkedTurn, awaiting_kind, build_resume_orchestrator
from agent.gating import GrantApproved
from agent.recompose import RecomposeError, recompose
from core.auth import via_api_token
from core.diagnostics import render_denial, render_revision
from core.exceptions import gone
from routes import deps
from routes.private_stream import while_visible
from runs import (
    AnsweredQuestionOut,
    ApprovalDecided,
    QuestionAnswered,
    Run,
    RunStatus,
    parse_last_event_id,
    sse_response,
)
from runs.stop import StopCause
from services.answers import (
    AnswerError,
    answer_result,
    answered_questions,
    questions_of,
)
from services.approval_grants import covered_by_grant, grantable
from services.exits import is_once
from services.plan_mode import PLAN_SUBMIT_TOOL
from services.settings_store import get_inactivity_timeout
from services.subagents import SubtreeStopper

router = APIRouter(prefix="/runs", tags=["runs"])
logger = logging.getLogger(__name__)

LAPSED_GRANT = render_denial(
    "this call was not run: this tool's conversation auto-approval is no longer in effect"
)

DENIED_HINT = (
    "the refusal covers what the call would have done, not only the call, so leave that undone "
    "unless the operator's words ask for another way; say what was not done, and go on with "
    "whatever does not depend on it"
)


def refusal_message(intent: str, written: str | None) -> str:
    """What the model is told in place of the result, when the operator said no.

    Denial and revision are different instructions: a denial read as "try again" repeats a
    refused act, and a revision read as a flat no ends in an apology. The operator's words
    are quoted; the intent decides the framing.
    """
    if intent == "revise":
        return render_revision(
            "the operator sent this back with changes and wants a revised version of it"
            + ("" if written else ", without saying what to change"),
            operator_words=written,
            hints=[
                "revise it and propose again",
                "do not carry on as though it had been approved, and do not abandon the work",
            ],
        )
    return render_denial(
        "the operator denied this action", operator_words=written, hints=[DENIED_HINT]
    )


class RunView(BaseModel):
    # The older fields are snake_case; the two conversation fields are camelCase to match
    # the newer surfaces (corpus, uploads, notifications).
    id: str
    kind: str
    status: str
    owner_id: str
    detail: str | None = None
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    ended_at: datetime | None = None
    last_seq: int
    awaiting_kind: AwaitingKind | None = None
    conversation_id: str | None = Field(default=None, serialization_alias="conversationId")
    conversation_title: str | None = Field(default=None, serialization_alias="conversationTitle")


def _view(run: Run, title: str | None) -> RunView:
    """One run for the client; the title is passed in so a listing resolves all in one query."""
    return RunView(
        id=run.id,
        kind=run.kind,
        status=run.status.value,
        owner_id=run.owner_id,
        detail=run.detail,
        error=run.error,
        created_at=run.created_at,
        started_at=run.started_at,
        ended_at=run.ended_at,
        last_seq=run.stream.last_seq,
        awaiting_kind=awaiting_kind(run),
        conversation_id=run.conversation_id,
        conversation_title=title,
    )


def _require_run(request: Request, run_id: str) -> Run:
    run = deps.registry(request).get(run_id)
    if run is None:
        raise gone("run")
    return run


async def _require_open_run(request: Request, run_id: str) -> Run:
    """The run, refused while it belongs to a private thread and the area is locked."""
    run = _require_run(request, run_id)
    if run.conversation_id is not None:
        await deps.require_private_open(request, run.conversation_id)
    return run


@router.get("", response_model=list[RunView])
async def list_runs(request: Request, active: Annotated[bool, Query()] = True) -> list[RunView]:
    """The operator's runs, newest first; ``active=True`` (default) keeps only non-terminal ones."""
    runs = deps.registry(request).list(deps.OPERATOR_ID)
    if active:
        runs = [r for r in runs if not r.is_terminal]
    runs.sort(key=lambda r: r.created_at, reverse=True)
    store = deps.store(request)
    if not deps.private_visible(request):
        hidden = await store.private_among(
            [r.conversation_id for r in runs if r.conversation_id is not None]
        )
        runs = [r for r in runs if r.conversation_id not in hidden]
    titles = await store.titles(
        [r.conversation_id for r in runs if r.conversation_id is not None], deps.OPERATOR_ID
    )
    return [_view(r, titles.get(r.conversation_id) if r.conversation_id else None) for r in runs]


@router.get("/{run_id}", response_model=RunView)
async def get_run(run_id: str, request: Request) -> RunView:
    run = await _require_open_run(request, run_id)
    titles = (
        await deps.store(request).titles([run.conversation_id], run.owner_id)
        if run.conversation_id is not None
        else {}
    )
    return _view(run, titles.get(run.conversation_id or ""))


@router.get("/{run_id}/events")
async def stream_run_events(
    run_id: str,
    request: Request,
    last_event_id: Annotated[int | None, Query()] = None,
):
    """SSE event stream. Reconnect with ``Last-Event-ID`` to replay missed events. A client
    on an API token tails the run without counting as the operator watching it."""
    run = await _require_open_run(request, run_id)
    after = parse_last_event_id(request.headers.get("last-event-id"), last_event_id)
    thread = run.conversation_id
    return sse_response(
        run,
        after,
        watching=not via_api_token(request.state),
        guard=None if thread is None else partial(while_visible, request, thread),
    )


class CancelRequest(BaseModel):
    #: The operator's Stop on their own thread: everything waiting in its inbox stays there,
    #: behind their next message, instead of starting the next turn.
    hold_inbox: bool = False


@router.post("/{run_id}/cancel", status_code=202)
async def cancel_run(
    run_id: str, request: Request, body: CancelRequest | None = None
) -> dict[str, str]:
    registry = deps.registry(request)
    run = registry.get(run_id)
    if run is not None and run.conversation_id is not None:
        await deps.require_private_open(request, run.conversation_id)
    held = None
    if body is not None and body.hold_inbox and run is not None and run.conversation_id:
        # Before the cancel, so the run ending finds the inbox already held.
        inbox = registry.inbox(run.conversation_id, run.owner_id)
        held = (inbox, inbox.stop())
    cancelled = await registry.cancel(run_id, cause=StopCause.operator)
    if not cancelled:
        if held is not None:
            held[0].undo_stop(held[1])
        run = registry.get(run_id)
        if run is None:
            raise gone("run")
        raise HTTPException(status_code=409, detail="This run has already ended.")
    stopper = deps.capabilities(request).get_optional(SubtreeStopper)
    if run is not None and run.conversation_id and stopper is not None:
        # The stopped agents' reports must not start a turn on the thread just stopped.
        inbox = registry.inbox(run.conversation_id, run.owner_id)
        mark = None if held is not None else inbox.stop()
        try:
            stopped = await stopper.stop_below(run.owner_id, run.conversation_id)
        except BaseException:
            if mark is not None:
                inbox.undo_stop(mark)
            raise
        if mark is not None and not stopped:
            inbox.undo_stop(mark)
    return {"status": "cancelling"}


@router.post("/{run_id}/make-room", status_code=202)
async def make_room(run_id: str, request: Request) -> dict[str, str]:
    """Pause unattended work, once its current model request ends, so this waiting run can go
    first. The paused run goes on by itself afterwards."""
    run = await _require_open_run(request, run_id)
    if not deps.registry(request).make_room(run.id):
        raise HTTPException(status_code=409, detail="There is nothing to pause for this run now.")
    return {"status": "pausing"}


class ApprovalDecision(BaseModel):
    tool_call_id: str
    approved: bool
    message: str | None = None  # shown to the model on denial
    override_args: dict[str, object] | None = None  # replace args on approval
    # "once" is this call only. "conversation" records a grant on the tool, so it isn't
    # re-prompted for the thread.
    scope: Literal["once", "conversation"] = "once"
    # Read only when `approved` is False; both stop the call and differ only in what the
    # model is told. "revise" asks for a different version, which models often mishandle
    # as a bare refusal. Generic: any deferred call can be sent back, a submitted plan is
    # just the first surface to offer it.
    intent: Literal["deny", "revise"] = "deny"


class QuestionReply(BaseModel):
    """What the operator said to one question."""

    # Labels as offered, not indices, so a reply can't land on the wrong option if the sides
    # disagree about order; the server checks them against the parked call regardless.
    selections: list[str] = Field(default_factory=list)
    # Always available: the options are the model's guesses, not the range of answers.
    text: str | None = None


class QuestionAnswer(BaseModel):
    """One parked ``ask_user_question`` call, answered; ``replies`` is positional, one per
    question, and the server keys each by its question's header."""

    tool_call_id: str
    replies: list[QuestionReply]


class ApprovalDecisions(BaseModel):
    decisions: list[ApprovalDecision] = Field(default_factory=list)
    answers: list[QuestionAnswer] = Field(default_factory=list)


class ApprovalOutcome(BaseModel):
    """What settling the park did: the resume, and the tools granted for the conversation.
    A once-only call's opt-in records nothing."""

    status: Literal["resuming"] = "resuming"
    granted: list[str] = Field(default_factory=list)


def _refuse_decision(run_id: str, detail: str, *, cause: Exception | None = None) -> NoReturn:
    """Log and raise the 409 for a decision the run can no longer take; the client shows
    ``detail`` to the operator as written."""
    logger.info("approval for run %s refused: %s", run_id, detail)
    raise HTTPException(status_code=409, detail=detail) from cause


@router.post("/{run_id}/approve", status_code=202)
async def approve_run(run_id: str, body: ApprovalDecisions, request: Request) -> ApprovalOutcome:
    """Settle everything a parked run awaits, permissions and answers, then resume it.

    One endpoint because a run parks and resumes once: a turn stopped on an approval and a
    question waits on a single set.
    """
    registry = deps.registry(request)
    run = await _require_open_run(request, run_id)
    if run.status is not RunStatus.awaiting_input or not isinstance(run.parked_payload, ParkedTurn):
        _refuse_decision(run_id, f"Already decided: the run is {run.status.value} now.")

    parked: ParkedTurn = run.parked_payload
    # The operator decides only calls not already settled by an active grant or by the
    # permission level refusing outright; those ride on the parked payload and merge back below.
    call_by_id = {call.tool_call_id: call for call in parked.requests.approvals}
    pending = set(call_by_id) - set(parked.settled)
    # Questions are always pending (nothing settles one ahead of the operator), and the run
    # resumes once, so a body missing an answer would resume a call with nothing to hand it.
    asked = {call.tool_call_id: call.args_as_dict() for call in parked.requests.calls}
    # Checked per pile, not against the union: a swapped id would pass a union check and
    # then index the wrong map below, giving a 500 instead of a 400.
    decided = {d.tool_call_id for d in body.decisions}
    answered = {a.tool_call_id for a in body.answers}
    if decided != pending or answered != set(asked):
        raise HTTPException(
            status_code=400,
            detail=(
                "These answers don't match what the run is waiting for. Expected approvals "
                f"{sorted(pending)} and answers to questions {sorted(asked)}."
            ),
        )

    # A once-only approval is the operator's alone, and so is one that replaces the call's
    # arguments: nothing re-reads what the replacement reaches (an address no one showed
    # the conversation, say). Refused before anything below changes.
    if any(
        d.approved
        and (d.override_args is not None or is_once(parked.requests.metadata.get(d.tool_call_id)))
        for d in body.decisions
    ):
        deps.require_operator(request)

    # Keyed by the parked call's headers, not anything the client sent: the client names the
    # options chosen and they are checked against the model's actual call, so transcript
    # and model can't see different questions.
    answers: dict[str, dict[str, list[str]]] = {}
    # The same replies as structure for the client's card, built from the same inputs.
    announced: list[QuestionAnswered] = []
    for answer in body.answers:
        replies = [(r.selections, r.text) for r in answer.replies]
        questions = questions_of(asked[answer.tool_call_id])
        try:
            answers[answer.tool_call_id] = answer_result(questions, replies)
        except AnswerError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        announced.append(
            QuestionAnswered(
                tool_call_id=answer.tool_call_id,
                answers=[
                    AnsweredQuestionOut(
                        question=one.question, selections=one.selections, text=one.text
                    )
                    for one in answered_questions(questions, replies)
                ],
            )
        )
    # Emitted only after every answer renders: a refused second answer settles nothing, so
    # an earlier frame would announce an answer the run never got.
    for frame in announced:
        _ = run.emit(frame)

    grants = deps.approval_grants(request)
    # Re-validate what a grant cleared: one revoked or lapsed while parked must not still
    # run its call. Every other settled call (a level's refusal or allow) has nothing to
    # re-check.
    settled = parked.settled
    active = (
        await grants.list(deps.OPERATOR_ID, parked.conversation_id)
        if parked.conversation_id is not None
        and any(isinstance(o, GrantApproved) for o in settled.values())
        else []
    )
    decisions: dict[str, ToolApproved | ToolDenied] = {}
    for call_id, outcome in settled.items():
        call = call_by_id.get(call_id)
        if isinstance(outcome, GrantApproved):
            covered = call is not None and covered_by_grant(
                call.tool_name, parked.requests.metadata.get(call_id), active
            )
            decisions[call_id] = ToolApproved() if covered else ToolDenied(message=LAPSED_GRANT)
        else:
            decisions[call_id] = outcome

    # New "allow for this conversation" grants chosen this batch. A once-only call is
    # approved but its opt-in is not honoured: the client was right to offer the choice.
    to_grant: list[str] = []
    for decision in body.decisions:
        if decision.approved:
            decisions[decision.tool_call_id] = ToolApproved(override_args=decision.override_args)
            granted_call = call_by_id[decision.tool_call_id]
            if (
                decision.scope == "conversation"
                and parked.conversation_id is not None
                and grantable(
                    granted_call.tool_name,
                    parked.requests.metadata.get(decision.tool_call_id),
                )
                and granted_call.tool_name not in to_grant
            ):
                to_grant.append(granted_call.tool_name)
        else:
            decisions[decision.tool_call_id] = ToolDenied(
                message=refusal_message(decision.intent, decision.message)
            )
            # The plan stays on screen and must stop saying it awaits an answer; only its
            # status moves, since a revision is written against it.
            if call_by_id[decision.tool_call_id].tool_name == PLAN_SUBMIT_TOOL and (
                conversation := parked.conversation_id
            ):
                _ = await deps.plan_mode(request).settle(
                    deps.OPERATOR_ID,
                    conversation,
                    "revising" if decision.intent == "revise" else "denied",
                    run=run,
                )

    # Decided now, so resolve the park's notification rather than waiting for terminal.
    # Idempotent.
    _ = await deps.notifications(request).resolve_for_run(deps.OPERATOR_ID, run_id)

    # A park restored after a restart holds no agent yet; its kind's composer rebuilds it.
    # When what it ran on is gone, no pending call runs and the run ends blocked.
    try:
        _ = await recompose(registry, run, parked)
    except RecomposeError as exc:
        reason = (
            f"This run could not be resumed after the restart ({exc}), "
            + "so its pending calls were not run."
        )
        _ = await registry.block_parked(run_id, reason, cause=StopCause.restart)
        _refuse_decision(run_id, reason, cause=exc)

    # The park's deps hold the agent's own withheld tools; nothing else here re-derives them.
    restored_disabled: frozenset[str] = (
        parked.compaction.deps.disabled_tools if parked.compaction is not None else frozenset()
    )
    orchestrator = build_resume_orchestrator(
        parked,
        decisions,
        answers=answers,
        # The bag the original turn ran with; resume is the only path approval-gated tools run on.
        capabilities=deps.capabilities(request),
        store=deps.store(request),
        # The operator's disabled set and current offline state apply on resume, so a tool
        # switched off while parked stays hidden; a gate missing here would miss exactly the
        # approval-gated calls. The level and workspace kind reach the gate through `RunDeps`
        # (`build_resume_orchestrator`), see `routes/deps.py`.
        disabled_tools=await deps.disabled_tools(
            request,
            # The run's kind, so a resumed unattended turn doesn't regain attended-only tools.
            kind=run.kind,
        )
        | restored_disabled,
    )
    # Recorded before resuming, which only schedules the turn: its inline grant check must
    # see them or a tool re-called in that turn would re-prompt. If the resume is refused,
    # the new grants are rolled back so a dead run leaves no standing auto-approval; only
    # new ones, since approving refreshes a grant held before this card opened.
    conv_id = parked.conversation_id
    already: set[str] = set()
    if to_grant and conv_id is not None:
        already = {g.tool_name for g in await grants.list(deps.OPERATOR_ID, conv_id)}
        for tool_name in to_grant:
            _ = await grants.grant(deps.OPERATOR_ID, conv_id, tool_name)
    # Resume runs under the operator's bounds, not registry defaults, or the setting would be
    # a half-truth on the only path approval-gated tools run on.
    settings_store = deps.settings_store(request)
    if (
        await registry.resume(
            run_id,
            orchestrator,
            inactivity_timeout_s=await get_inactivity_timeout(settings_store, deps.OPERATOR_ID),
        )
        is None
    ):
        if to_grant and conv_id is not None:
            for tool_name in to_grant:
                if tool_name not in already:
                    await grants.revoke(deps.OPERATOR_ID, conv_id, tool_name)
        _refuse_decision(run_id, "Already decided: the run could not be resumed.")
    # Emitted after `resume` returns and before anything awaits, so these frames precede
    # every event the resumed turn produces; a refused resume announces nothing.
    for d in body.decisions:
        _ = run.emit(ApprovalDecided(tool_call_id=d.tool_call_id, approved=d.approved))
    return ApprovalOutcome(granted=to_grant)
