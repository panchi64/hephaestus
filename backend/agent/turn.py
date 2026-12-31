"""One turn, driven to its end: an answer, a park, or a stop at a bound.

The loop around ``agent.iter()``: the initial model pass, then a continuation for each
batch of deferred calls that settles without the operator, sharing one no-progress guard
and usage accumulator. It emits the live gauge frame per response, drains
mid-run steering at both boundaries, and handles the stops that are state rather than
errors (first-token timeout, loop breaker, context overflow, a call needing the operator).

Both orchestrators and the verifier's corrective re-attempt run it. Policy lives
elsewhere (``gating.py``, ``parking.py``, ``folding.py``, ``model_errors.py``); this is
control flow. It reads no settings itself: the caller passes one object so every bound and
frame measures against the same values.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace

import httpx2
from pydantic_ai import (
    AgentRun,
    DeferredToolRequests,
    DeferredToolResults,
    ModelMessage,
    ModelRequest,
    ModelRequestNode,
    ModelResponse,
    RunUsage,
    ToolDenied,
    UsageLimits,
)
from pydantic_ai.exceptions import (
    ContentFilterError,
    FallbackExceptionGroup,
    ModelAPIError,
    ModelHTTPError,
    ModelRequestTimeout,
    OutputTokenLimitExceeded,
    ToolRetriesExceeded,
    UsageLimitExceeded,
)
from pydantic_ai.messages import TextPart, ThinkingPart, UserContent
from pydantic_ai.tools import DeferredToolApprovalResult

from core.config import Settings
from core.container import ServiceContainer
from core.exceptions import ModelLoadError
from runs import AnswerRetracted, LimitNotice, QueuedMessage, Run
from runs.events.lifecycle import EndCode
from runs.events.tools import ToolFailed
from runs.lanes import is_attended
from runs.stop import StopCause
from services.conversations import ConversationBinding, ConversationStore
from services.home.reads import FileReads
from services.notifications import NotificationService
from services.vm.guest_writes import GuestWrites
from tools import NO_DISABLED_TOOLS, RunDeps
from tools.home import reads_key
from tools.provenance import observe_operator
from tools.report import report_filed
from tools.standing_files import watch_standing

from .compaction_context import CompactionContext
from .factory import TurnAgent
from .flush import tool_outcomes
from .folding import compact_and_retry
from .gating import settle_deferred
from .history import TurnStart, stopped_history, without_cut_response
from .injected import framed, injected_part
from .meta import LoopBreaker, LoopDetected
from .metrics import turn_metrics
from .model_errors import (
    CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL,
    CONTEXT_OVERFLOW_DETAIL,
    context_limit_message,
    is_context_overflow,
    is_transient,
    model_load_hint,
)
from .open_tasks import open_tasks_notice
from .park_notice import ParkNotices
from .parking import DEFAULT_BINDING, park_for_input
from .translate import InFlightResponse, stream_agent_run

logger = logging.getLogger(__name__)

# Shared empty bag for the no-capabilities default; never mutated, so safe to share.
NO_CAPS = ServiceContainer()


@dataclass
class TurnResult:
    """What one turn produced: a final answer (None if it parked, blocked or hit a bound)
    and the history to continue from."""

    answer: str | None
    messages: list[ModelMessage] = field(default_factory=list)
    # A verifier correction's [reject_idx, nudge_idx] range to drop on persist.
    clean_drop: tuple[int, int] | None = None
    # The reason a bound stopped the turn (`run.status is blocked`), persisted by `finalize`
    # as a marker on the branch node (`ConversationStore.record`).
    blocked_reason: str | None = None
    #: The binding an answered turn ended under, carrying any level `plan_enter` or an
    #: approved plan moved it to, so a verifier correction continues at that level.
    binding: ConversationBinding | None = None
    #: Whether a spawned agent filed its report during the turn.
    reported: bool = False
    #: Model requests the turn has spent, counted across its segments.
    requests_used: int = 0


def turn_deps(
    run: Run,
    *,
    caps: ServiceContainer = NO_CAPS,
    disabled_tools: frozenset[str] = NO_DISABLED_TOOLS,
    conversation_id: str | None = None,
    binding: ConversationBinding = DEFAULT_BINDING,
    workspace_key: str = "",
    ledger_prompt_message_id: str | None = None,
) -> RunDeps:
    """The ``RunDeps`` a turn runs its agent with.

    A function because a compaction summary is written on the turn's own agent
    (``agent/compaction_summary.py``) and must render the same brief and offer the same
    tools; the workspace, level, disabled set and capability bag shape both.
    """
    return RunDeps(
        run=run,
        owner_id=run.owner_id,
        # The whole capability bag as one handle; a tool resolves what it needs by type.
        caps=caps,
        disabled_tools=disabled_tools,
        conversation_id=conversation_id,
        # From the conversation's stored binding, never a live request: switching the
        # active project must not change a running thread.
        project_id=binding.project_id,
        worktree=binding.worktree,
        leases_from=binding.leases_from,
        checkout_read_only=binding.checkout_read_only,
        # The toolset stack marks tools reaching past it, enforcing the level before a call runs.
        permission=binding.permission,
        # Which tools the thread's agent is offered at all, before anything else withholds.
        tool_access=binding.tools,
        permission_ceiling=binding.permission_ceiling,
        reports_to_parent=binding.spawned,
        # Empty (an operator's turn) fills in from the conversation. A sub-agent passes the
        # launching thread's workspace or a delegated child's (`services/workspace.py`).
        workspace_key=workspace_key,
        ledger_prompt_message_id=ledger_prompt_message_id,
    )


#: The wait before each resend of a request a transient model error cut short.
TRANSIENT_BACKOFF_S = (2.0, 8.0)
_JITTER = 0.2
#: The longest a provider's Retry-After is honoured for.
RETRY_AFTER_CAP_S = 60.0

TURN_LIMIT_DETAIL = "stopped: reached the agent's request limit"
#: Read after the stop cause ("stopped by a refusal: …"), so it doesn't repeat it.
REFUSAL_DETAIL = "the model's provider declined the request{policy}"
REFUSAL_MESSAGE = "The model's provider declined the request{policy}, so nothing was answered."
#: A provider's category is echoed only when it is a bare word, never its free text.
_REFUSAL_CATEGORY = re.compile(r"[a-z][a-z_-]{0,31}")

OUTPUT_LIMIT_DETAIL = "stopped: the model's response ran past its output limit twice in a row"
OUTPUT_LIMIT_NOTICE = (
    "Your last response ran past the model's output limit, so its unfinished part was dropped: "
    "only the calls whose results are above ran. Carry on in smaller steps: write a long file in "
    "parts, and make fewer calls at once."
)
OUTPUT_LIMIT_UNRUN = "not run: the model's response was cut off at its output limit"

FIRST_TOKEN_MESSAGE = (
    "the model sent nothing for {waited_s:.0f}s after the request; the server may be stalled, "
    "or still reading a very long prompt"
)


def transient_wait_s(exc: Exception, retries: int) -> float:
    """Wait before resend number ``retries`` (1-based): Retry-After floored at the backoff
    step and capped, else the step with ±20% jitter."""
    step = TRANSIENT_BACKOFF_S[min(retries, len(TRANSIENT_BACKOFF_S)) - 1]
    step *= random.uniform(1 - _JITTER, 1 + _JITTER)
    advised = exc.retry_after if isinstance(exc, ModelAPIError) else None
    if advised is None:
        return step
    return min(max(advised, step), RETRY_AFTER_CAP_S)


def first_event_wait_s(exc: Exception) -> float | None:
    """The bound a request ran out of before producing anything, else None."""
    if isinstance(exc, ModelRequestTimeout) and exc.setting == "first_event_timeout":
        return exc.timeout
    return None


def _leaves(failure: Exception) -> Iterator[Exception]:
    if isinstance(failure, ExceptionGroup):
        for member in failure.exceptions:
            yield from _leaves(member)
    else:
        yield failure


def _chain_rank(exc: Exception) -> int:
    if is_context_overflow(exc):
        return 1
    return 2 if is_transient(exc) else 0


def chain_failure(group: ExceptionGroup[Exception]) -> Exception:
    """The failure that speaks for a chain: one the operator must fix, then a prompt too long,
    which folding fixes and a resend can't, then a transient one. A first-event timeout only
    when all are one."""
    failures = list(_leaves(group))
    others = [exc for exc in failures if first_event_wait_s(exc) is None]
    return min(others, key=_chain_rank) if others else failures[0]


def refused_response(history: Sequence[ModelMessage]) -> ModelResponse | None:
    """The history's last response when the provider's content filter ended it."""
    tail = history[-1] if history else None
    if isinstance(tail, ModelResponse) and tail.finish_reason == "content_filter":
        return tail
    return None


def refusal_policy(refused: ModelResponse | None) -> str:
    """The provider's refusal category as a phrase for the templates, or empty."""
    details = refused.provider_details if refused is not None else None
    category = details.get("refusal_category") if details else None
    if not isinstance(category, str) or _REFUSAL_CATEGORY.fullmatch(category) is None:
        return ""
    return f" under its {category.replace('_', ' ').replace('-', ' ')} policy"


class _ReportFiled(Exception):
    """Raised at the request that would follow a filed report, which is never sent."""

    def __init__(self, request: ModelRequest) -> None:
        super().__init__("report filed")
        self.request: ModelRequest = request


def _request_limits(max_requests: int | None) -> UsageLimits:
    """No request budget unless the agent set one; explicit because the library caps at 50
    requests when ``usage_limits`` is omitted."""
    return UsageLimits(request_limit=max_requests)


def _resume_point(messages: list[ModelMessage]) -> list[ModelMessage] | None:
    """The history to resume a stopped turn from, ending in the request to send again.

    A stream cut mid-answer leaves its partial response at the tail; dropping it re-sends
    the request that produced it. None when there is no request to resume from.
    """
    history = messages[:-1] if messages and isinstance(messages[-1], ModelResponse) else messages
    if not history or not isinstance(history[-1], ModelRequest):
        return None
    return history


def _observe_queued(deps: RunDeps, queued: Sequence[QueuedMessage]) -> None:
    """The operator's own steering messages; reports, notices and plugins' posts are not
    theirs."""
    for message in queued:
        if message.is_operators_words:
            observe_operator(deps, message.text)


async def _queue_outside_edits(deps: RunDeps, run: Run) -> None:
    """Queue a notice of the files the agent read that someone else changed since."""
    reads = deps.caps.get_optional(FileReads)
    writes = deps.caps.get_optional(GuestWrites)
    if reads is None:
        return
    notice = await reads.outside_changes_notice(reads_key(deps), writes)
    if notice is not None:
        _ = run.messages.enqueue(notice, source="system", notice="files-changed")


async def drive_turn(
    run: Run,
    agent: TurnAgent,
    *,
    settings: Settings,
    prompt: str | Sequence[UserContent] | None = None,
    message_history: list[ModelMessage] | None = None,
    deferred_results: DeferredToolResults | None = None,
    announced: set[str],
    caps: ServiceContainer = NO_CAPS,
    conversation_id: str | None = None,
    disabled_tools: frozenset[str] = NO_DISABLED_TOOLS,
    binding: ConversationBinding = DEFAULT_BINDING,
    vision: bool = True,
    partial_history_ref: list[Callable[[], list[ModelMessage]]] | None = None,
    store: ConversationStore | None = None,
    compaction: CompactionContext | None = None,
    turn_start: TurnStart | None = None,
    correcting: bool = False,
    workspace_key: str = "",
    reported: bool = False,
    max_requests: int | None = None,
    requests_used: int = 0,
    ledger_prompt_message_id: str | None = None,
    operator_words: str | None = None,
) -> TurnResult:
    """Drive one turn to its end: an answer, a park, or a stop at a bound.

    ``turn_start`` is the persistence boundary, where this turn's own messages begin in the
    replayed history, held as one shared mutable object because an in-turn fold moves it;
    the persist, flush hooks and park all read through it.

    ``compaction`` is what this turn may fold with, ``None`` if it cannot (stateless, or
    compaction off). ``correcting`` marks a verifier re-attempt, where folding is refused:
    its drop range holds absolute pre-fold indices. ``reported`` carries a spawned agent's
    filed report into that re-attempt, which is the same turn.

    ``operator_words`` is what the operator typed, and the only part of ``prompt`` whose
    addresses count as seen: the rest is chassis text, recalled memory, or on a wake turn
    a report, none of it the operator's."""
    deps = turn_deps(
        run,
        caps=caps,
        disabled_tools=disabled_tools,
        conversation_id=conversation_id,
        binding=binding,
        workspace_key=workspace_key,
        ledger_prompt_message_id=ledger_prompt_message_id,
    )
    deps.reported = reported
    if operator_words is not None:
        observe_operator(deps, operator_words)
    # Catches what a process an earlier turn left running has changed since.
    _ = await watch_standing(deps)
    usage_limits = _request_limits(max_requests)
    # Segments share one no-progress guard and usage accumulator, so a granted tool the
    # model keeps re-calling can't reset the guard by deferring on each hop.
    loop_breaker = LoopBreaker(repeat_threshold=settings.loop_repeat_threshold)
    # Seeded with earlier segments' requests so the cap bounds the whole turn, queued-message
    # continuations included.
    usage = RunUsage(requests=requests_used)
    open_tasks_raised = False

    def report_progress(history: list[ModelMessage]) -> None:
        # A live gauge frame as each response lands. Also a cooperative-cancel check,
        # redundant with the task cancel `RunRegistry.cancel()` issues, for when something
        # upstream swallows that CancelledError (a tool catching too broadly).
        if run.cancel_requested:
            raise asyncio.CancelledError()
        _ = run.emit(turn_metrics(run, history, settings=settings))

    # Rebound each iteration by `agent.iter()`; None only if a bound trips before the
    # context manager assigns it, which the except blocks guard against.
    agent_run: AgentRun[RunDeps, DeferredToolRequests | str] | None = None

    def _partial_history() -> list[ModelMessage]:
        return list(agent_run.ctx.state.message_history) if agent_run is not None else []

    in_flight = InFlightResponse()
    # The history a failed request is about to be re-sent from. It stands in for the run's
    # own, which still ends on the partial answer the retry took off the screen.
    resending: list[ModelMessage] | None = None

    def _stopped_history() -> list[ModelMessage]:
        """The turn so far as a stop records it. Sync, since the flush hooks call it from
        outside this task."""
        if resending is not None:
            return list(resending)
        return stopped_history(_partial_history(), in_flight.read())

    def _stop(
        notice: LimitNotice,
        detail: str,
        code: EndCode,
        cause: StopCause,
        history: list[ModelMessage] | None = None,
    ) -> TurnResult:
        _ = run.emit(notice)
        run.block(detail)
        run.end_code = code
        run.stop_cause = cause
        kept = _stopped_history() if history is None else history
        return TurnResult(answer=None, messages=kept, blocked_reason=detail)

    def _retract(response: ModelResponse) -> None:
        """Take a dropped response's text off the screen."""
        text = sum(len(p.content) for p in response.parts if isinstance(p, TextPart))
        thinking = sum(len(p.content) for p in response.parts if isinstance(p, ThinkingPart))
        if text or thinking:
            _ = run.emit(AnswerRetracted(text_chars=text, thinking_chars=thinking))

    def _first_token_stop(waited_s: float) -> TurnResult:
        detail = f"stopped: {FIRST_TOKEN_MESSAGE.format(waited_s=waited_s)}"
        return _stop(
            LimitNotice(limit="time", message=detail),
            detail,
            "first_token",
            StopCause.time_limit,
        )

    def _refusal_stop(history: list[ModelMessage]) -> TurnResult:
        # The refused response is dropped, so the provider's refusal text (it can carry
        # links) and any text streamed before the refusal never reach history.
        refused = refused_response(history)
        if refused is not None:
            history = history[:-1]
            _retract(refused)
        policy = refusal_policy(refused)
        return _stop(
            LimitNotice(limit="refusal", message=REFUSAL_MESSAGE.format(policy=policy)),
            REFUSAL_DETAIL.format(policy=policy),
            "refusal",
            StopCause.refusal,
            history,
        )

    def ends_on_report() -> bool:
        """A report filed in this drive is an unattended agent's last act. One carried in (a
        verifier re-attempt) leaves the after-validate refusal as the guard, and an operator
        typing in the thread still gets the answer they are reading."""
        return deps.reported and not reported and not is_attended(run.kind)

    async def _inject_queued(node: ModelRequestNode[RunDeps, object]) -> None:
        if ends_on_report():
            raise _ReportFiled(node.request)
        # Mid-run steering: amend the not-yet-sent request with the messages queued since
        # the last one. The node is yielded before streaming, so no in-flight stream is
        # touched; a request mixing tool returns with these messages is split on persist
        # (`split_injected_requests`) and replays wire-identically, as the library re-merges
        # consecutive requests.
        #
        # Rebinds `parts` to a new list: on a regenerate the request reuses the parts list
        # the store shares by reference, so appending would graft the steering text into the
        # operator's original bubble. Same invariant as `with_turn_context`.
        await _queue_outside_edits(deps, run)
        queued = run.drain_messages()
        _observe_queued(deps, queued)
        if queued:
            node.request.parts = [*node.request.parts, *(injected_part(m) for m in queued)]

    if partial_history_ref is not None:
        # Lets a stop from outside flush the partial state at any point, even mid-response or
        # before the first step lands (`TurnFlush`).
        partial_history_ref[:] = [_stopped_history]

    # One recovery per turn: a second overflow after a fold means something folding can't
    # reach (one enormous tool result, an attachment), and re-folding would strip the
    # thread's memory for nothing.
    compacted = False
    transient_retries = 0
    # The request whose response was last cut at the output limit. Two in a row stop the turn;
    # a whole response between them shows the model can carry on.
    cut_at: int | None = None

    while True:
        # Redundant cancel check at the segment boundary (see `report_progress`).
        if run.cancel_requested:
            raise asyncio.CancelledError()
        try:
            async with agent.iter(
                prompt,
                deps=deps,
                message_history=message_history,
                deferred_tool_results=deferred_results,
                usage_limits=usage_limits,
                usage=usage,
            ) as agent_run:
                resending = None
                await stream_agent_run(
                    agent_run,
                    run,
                    announced=announced,
                    loop_breaker=loop_breaker,
                    on_step=report_progress,
                    on_request_node=_inject_queued,
                    first_event_bounded=settings.first_token_timeout_s is not None,
                    in_flight=in_flight,
                )
                result = agent_run.result
                assert result is not None
        except _ReportFiled as filed:
            # The unsent request holds the calls' returns; kept, so no call dangles and the
            # next turn's prompt merges into it.
            history = _partial_history()
            if not history or history[-1] is not filed.request:
                history.append(filed.request)
            run.set_metrics(turn_metrics(run, history, settings=settings))
            # "" rather than None: `finalize` records a turn with an answer, and there is
            # nothing to verify.
            return TurnResult(
                answer="",
                messages=history,
                binding=replace(binding, permission=deps.permission),
                reported=True,
                requests_used=usage.requests,
            )
        except UsageLimitExceeded:
            return _stop(
                LimitNotice(limit="turn_limit", message=TURN_LIMIT_DETAIL),
                TURN_LIMIT_DETAIL,
                "turn_limit",
                StopCause.turn_limit,
            )
        except ContentFilterError as exc:
            logger.warning("provider refused the request: %s", exc)
            return _refusal_stop(_partial_history())
        except LoopDetected as exc:
            return _stop(
                LimitNotice(limit="loop", message=str(exc)),
                "stopped: repeated an action without making progress",
                "loop",
                StopCause.loop,
            )
        except ToolRetriesExceeded as exc:
            # An unknown tool's name is text the model wrote, so it isn't echoed.
            failed = (
                "kept calling a tool that doesn't exist"
                if exc.last_cause == "unknown_tool"
                else f"`{exc.tool_name}` kept failing"
            )
            detail = f"stopped: {failed} past its retry limit"
            return _stop(
                LimitNotice(limit="retries", message=detail), detail, "retries", StopCause.error
            )
        except OutputTokenLimitExceeded as exc:
            logger.warning("the model's response hit its output limit: %s", exc)
            cut = without_cut_response(_partial_history(), tool_outcomes(run))
            if cut is None:
                raise
            if cut.dropped is not None:
                _retract(cut.dropped)
            for call in cut.unfinished:
                _ = run.emit(
                    ToolFailed(
                        tool_call_id=call.tool_call_id,
                        name=call.tool_name,
                        error=OUTPUT_LIMIT_UNRUN,
                    )
                )
            if cut_at is not None and usage.requests <= cut_at + 1:
                return _stop(
                    LimitNotice(limit="retries", message=OUTPUT_LIMIT_DETAIL),
                    OUTPUT_LIMIT_DETAIL,
                    "retries",
                    StopCause.error,
                    cut.settled,
                )
            cut_at = usage.requests
            notice = framed(OUTPUT_LIMIT_NOTICE, "system", notice="output-limit")
            resending = message_history = [*cut.settled, ModelRequest(parts=[notice])]
            _ = run.emit(
                LimitNotice(
                    limit="continue",
                    message="The model's response ran past its output limit; trying again",
                )
            )
            prompt = None
            deferred_results = None
            continue
        except (ModelAPIError, httpx2.TransportError, FallbackExceptionGroup) as caught:
            exc = chain_failure(caught) if isinstance(caught, FallbackExceptionGroup) else caught
            if (waited := first_event_wait_s(exc)) is not None:
                return _first_token_stop(waited)
            # Context overflow: the overrunning request is still the history's tail and would
            # replay every later turn, so fold once and re-send it against the summary. If
            # nothing folds, folding is refused, or the retry overruns, it is a definitive
            # ceiling: stop and name it rather than silently dropping content.
            if is_context_overflow(exc):
                rebuilt = (
                    None
                    if compacted or correcting or compaction is None or turn_start is None
                    else await compact_and_retry(
                        run,
                        # This segment's agent and deps: on a resume the context's deps hold
                        # the run that parked, not the one now driving.
                        replace(compaction, agent=agent, deps=deps),
                        partial_history=_partial_history(),
                        turn_start=turn_start,
                    )
                )
                if rebuilt is not None:
                    compacted = True
                    # The library pops the trailing request and re-sends its parts, so the
                    # overrunning request is retried against the folded history.
                    prompt = None
                    message_history = rebuilt
                    deferred_results = None
                    continue
                # Carried as the detail, not just prose: the client offers "Compact and
                # retry" on it, which would loop if the turn already folded.
                detail = (
                    CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL if compacted else CONTEXT_OVERFLOW_DETAIL
                )
                return _stop(
                    LimitNotice(
                        limit="context",
                        message=context_limit_message(run, compacted=compacted),
                        detail=detail,
                    ),
                    detail,
                    "context_overflow",
                    StopCause.context_full,
                )
            hint = model_load_hint(exc) if isinstance(exc, ModelHTTPError) else None
            if hint is not None:
                raise ModelLoadError(hint) from exc
            # Transient failures are re-sent from the last complete request a few times first.
            resume = _resume_point(_partial_history()) if is_transient(exc) else None
            if resume is None or transient_retries >= settings.auto_continue_transient_max:
                if exc is caught:
                    raise
                # The group's own message names none of its failures.
                raise exc from caught
            transient_retries += 1
            resending = resume
            run.preparing_calls.clear()
            if run.step_text_chars or run.step_thinking_chars:
                _ = run.emit(
                    AnswerRetracted(
                        text_chars=run.step_text_chars, thinking_chars=run.step_thinking_chars
                    )
                )
                run.step_text_chars = run.step_thinking_chars = 0
            wait_s = transient_wait_s(exc, transient_retries)
            _ = run.emit(
                LimitNotice(
                    limit="continue",
                    message=(
                        "The model connection failed; retrying in "
                        + f"{wait_s:.0f}s ({transient_retries} of "
                        + f"{settings.auto_continue_transient_max})"
                    ),
                )
            )
            # A wait can outlast the inactivity bound, and nothing else is emitting.
            async with run.keepalive():
                await asyncio.sleep(wait_s)
            prompt = None
            message_history = resume
            deferred_results = None
            continue

        output = result.output
        messages = result.all_messages()
        # Counted off the full replayed history, so segments need no accumulator.
        run.set_metrics(turn_metrics(run, messages, settings=settings))
        # The library raises only for a refusal with nothing to show; one after some text
        # arrives here as an answer.
        if (refused := refused_response(messages)) is not None:
            logger.warning("provider refused the request: %s", refused.provider_details)
            return _refusal_stop(messages)
        # A turn is unfinished while a call awaits permission or an answer (`ask_user`);
        # both arrive on the same object.
        if not (isinstance(output, DeferredToolRequests) and (output.approvals or output.calls)):
            # An open task list gets one word before stopping, but not after a spawned
            # agent's report, which told it to end without another, nor in a turn that
            # takes no messages, where the notice would wait to wake a turn of its own.
            if (
                not open_tasks_raised
                and run.takes_messages
                and conversation_id is not None
                and not deps.reported
                and not run.messages.has_deliverable()
            ):
                notice = await open_tasks_notice(caps, run.owner_id, conversation_id)
                if notice is not None:
                    open_tasks_raised = True
                    _ = run.messages.enqueue(notice, source="system", notice="open-tasks")
            # Something queued while the model worked: continue the same run (stream, loop
            # guard, timeouts) with it as the next user request(s); `prompt=None` plus a
            # history ending in a user request is the regenerate shape.
            #
            # Through `injected_part` like the boundary above: most sub-agent reports land
            # here, and a bare report would credit the operator with words they never read
            # in the history every later turn replays.
            pending = run.drain_messages()
            _observe_queued(deps, pending)
            if pending:
                message_history = messages + [
                    ModelRequest(parts=[injected_part(m)]) for m in pending
                ]
                prompt = None
                deferred_results = None
                continue
            answer = output if isinstance(output, str) else None
            return TurnResult(
                answer=answer,
                messages=messages,
                binding=replace(binding, permission=deps.permission),
                reported=deps.reported,
                requests_used=usage.requests,
            )

        if ends_on_report():
            # A call that deferred from its own body beside the report is answered refused
            # rather than parked; the next request node then ends the turn.
            refusal = report_filed()
            prompt = None
            message_history = messages
            deferred_results = DeferredToolResults(
                approvals={
                    c.tool_call_id: ToolDenied(message=refusal.message) for c in output.approvals
                },
                calls={c.tool_call_id: refusal for c in output.calls},
            )
            continue
        # Rule on each deferred approval (level, grants) in `gating.py`. Questions
        # (`output.calls`) skip it: those rulings answer "may this run".
        settled, manual = await settle_deferred(
            run,
            output.approvals,
            caps=caps,
            conversation_id=conversation_id,
            # The live level: `plan_enter` and an approved plan move it mid-turn
            # (`tools/plan.retarget`).
            permission=deps.permission,
            metadata=output.metadata,
        )
        if manual or output.calls:
            await park_for_input(
                run,
                agent,
                messages,
                output,
                announced,
                settled=settled,
                notifications=caps.get_optional(NotificationService),
                holds=caps.get_optional(ParkNotices),
                store=store,
                conversation_id=conversation_id,
                # Live level, so a resume after a revision request stays in plan mode.
                binding=replace(binding, permission=deps.permission),
                vision=vision,
                # So a resume can recover from an overflow: the thread may be near its ceiling.
                compaction=compaction,
                # `deps.workspace_key`, not the argument, which may still be the empty default.
                workspace_key=deps.workspace_key,
                max_requests=max_requests,
                requests_used=usage.requests,
                ledger_prompt_message_id=ledger_prompt_message_id,
            )
            return TurnResult(answer=None, messages=messages)
        # Everything settled without the operator: continue the same turn inline, sharing
        # the budget, guard and usage. Refused calls return to the model as denials. The
        # notification resolve is normally a no-op but idempotent, so no multi-hop history
        # leaves an approval_needed dangling.
        notifications = caps.get_optional(NotificationService)
        if notifications is not None:
            with suppress(Exception):
                _ = await notifications.resolve_for_run(run.owner_id, run.id)
        prompt = None
        message_history = messages
        approvals: dict[str, DeferredToolApprovalResult | bool] = {**settled}
        deferred_results = DeferredToolResults(approvals=approvals)
