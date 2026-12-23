"""Carrying words between the agents of a delegation tree: a finished agent's report up to
the thread that spawned it, and a message from one agent to another.

Both go into the recipient's inbox (``runs/inbox.py``), as the operator's mid-turn messages
do. A running recipient takes them at its next model request; an idle one is started by
the inbox dispatcher (``_inbox_dispatch.py``), which keeps the tree's unattended-turn budget.

Every report says how the work ended. A spawned agent files one with ``subagent_report``
(``tools/report.py``), held here by run until it ends. An unattended turn ending without
one is reported failed. One that a limit cut off first gets a single short turn to file it,
and one that ended with the process is reported at the next start.

Three turns end unreported with nothing to say: the operator talking to the agent in its
own thread, an agent waiting on the ones it spawned, and one woken after it had reported by
a message its parent did not send.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from core.bounded import BoundedDict
from core.diagnostics import plain_error
from core.exceptions import NotFoundError
from core.fork import MergeReport
from core.keyed_locks import KeyedLocks
from core.untrusted import elide_middle_fenced
from harness.manifest import HarnessContext
from harness.manifests._inbox_dispatch import WAKE_CHAIN_LIMIT, WAKE_KIND, InboxDispatcher
from harness.manifests._subagent_tree import Settling, working_children
from models.subagent import SubagentRecord
from runs import QueuedMessage, Run, RunRegistry, RunStatus
from runs.events import MessageSource, now_utc
from runs.lanes import is_attended, is_chat_turn
from runs.stop import StopCause, stopped_phrase
from services.conversations import ConversationStore
from services.home.paths import Place
from services.home.table import child_worktree_name
from services.projects import ProjectStore, WorktreeManager
from services.projects.repo import WorktreeError, branch_for, child_branch_for
from services.subagent_store import SubagentStore
from services.subagents import FiledReport
from services.subagents.callsigns import designation
from services.subagents.report import report_heading
from services.vm import ConversationMachines
from services.workspace import split_workspace_key

logger = logging.getLogger(__name__)

__all__ = [
    "NO_REPORT",
    "OPERATOR_STOPPED",
    "RESPAWN_HINT",
    "STOPPED_LAST_REPLY",
    "WAKE_CHAIN_LIMIT",
    "WAKE_KIND",
    "SubagentWake",
    "report_text",
]

#: How many stopped threads are remembered, with who stopped each.
_STOPS_CACHED = 512

#: What a parent is told about an agent the operator stopped.
OPERATOR_STOPPED = (
    "The operator stopped this agent. Don't relaunch it or redo its task unless the operator asks."
)

#: What a parent is told about an agent it stopped itself.
RESPAWN_HINT = "Spawn a new agent if the work still needs doing."

#: How many changed files a parked sub-agent's note names before counting the rest.
_FILES_LISTED = 20

#: How many filed reports wait for their run to end. One per running sub-agent at most.
_FILED_CACHED = 256

#: What introduces a stopped agent's last reply, which it never filed as a report.
STOPPED_LAST_REPLY = "Its last reply in its own thread, which is not a report:"

#: What an unattended turn that ended without filing a report is settled with.
NO_REPORT = "it ended without reporting"

#: What an agent a limit cut off before it reported is woken with, once.
GRACE_NOTE = (
    "Your turn was stopped ({reason}) before you filed your report. Don't continue the work. "
    + "Call `subagent_report` now: what you finished, what is left, and anything your parent "
    + "must know to pick it up."
)

#: What wakes an agent whose parent still waits on it once the operator has talked to it.
STILL_OWED = (
    "The operator's turn in this thread has ended, and the agent that spawned you is still "
    + "waiting on your task. Finish what is left of it, then file your report."
)

#: What wakes an agent waiting on others when the last of them ends with nothing new to say.
NOBODY_LEFT = (
    "None of your agents is working any more, and no report from them is on its way. Finish "
    + "what is left of your task, then file your report."
)

#: The stops after which an unreported agent is woken once to report.
_GRACED_CAUSES = frozenset({StopCause.time_limit, StopCause.turn_limit})


@dataclass(frozen=True)
class _Outcome:
    status: str
    summary: str | None
    error: str | None
    cause: StopCause | None = None
    #: The status of the report ``summary`` is, when the agent filed one rather than this
    #: being its last reply.
    filed: str | None = None


@dataclass(frozen=True)
class _Stop:
    #: Who stopped the thread's own agent; None when only the agents below it were stopped.
    cause: StopCause | None
    #: Who last asked for a stop reaching the agents below, and when by monotonic clock; None
    #: for a stop known only from a run's end.
    asked: tuple[StopCause, float] | None = None


class SubagentWake:
    """Delivers reports and messages between the agents of a delegation tree."""

    def __init__(
        self, ctx: HarnessContext, records: SubagentStore, dispatcher: InboxDispatcher
    ) -> None:
        self._ctx: HarnessContext = ctx
        self._records: SubagentStore = records
        self._dispatcher: InboxDispatcher = dispatcher
        self._conversations: ConversationStore = ctx.services.get(ConversationStore)
        self._runs: RunRegistry = ctx.services.get(RunRegistry)
        # Reports filed by runs still going, by run id. In memory like the runs themselves,
        # which a restart ends anyway.
        self._filed: BoundedDict[str, FiledReport] = BoundedDict(_FILED_CACHED)
        self._stops: BoundedDict[str, _Stop] = BoundedDict(_STOPS_CACHED)
        # The outcome a limit left, by agent thread, while that agent takes its report turn.
        self._graced: dict[str, _Outcome] = {}
        self._settling: Settling = dispatcher.settling
        # One hand-back at a time per parent, so each names the others truthfully and the
        # last one in names nobody.
        self._handing_back: KeyedLocks[str] = KeyedLocks()

    def note_stop(self, conversation_id: str, cause: StopCause) -> None:
        """Remember who is stopping this thread, for a refusal to name and for launches in
        flight below it."""
        self._stops[conversation_id] = _Stop(cause, (cause, time.monotonic()))

    def note_stop_below(self, conversation_id: str, cause: StopCause) -> None:
        """Remember who is stopping the agents below this thread, for launches in flight. Who
        stopped the thread's own agent stays as it was."""
        asked = (cause, time.monotonic())
        self._stops[conversation_id] = _Stop(self.stop_cause(conversation_id), asked)

    def stop_cause(self, conversation_id: str) -> StopCause | None:
        """Who stopped the agent in this thread, when this process saw it happen."""
        stop = self._stops.get(conversation_id)
        return stop.cause if stop is not None else None

    def stopped_since(self, conversation_id: str, since: float) -> StopCause | None:
        """Who asked for this thread, or the agents below it, to stop at or after ``since``,
        by monotonic clock."""
        stop = self._stops.get(conversation_id)
        if stop is None or stop.asked is None:
            return None
        cause, at = stop.asked
        return cause if at >= since else None

    def file(self, run_id: str, report: FiledReport) -> None:
        """Hold a spawned agent's report until its run ends. A second one replaces it."""
        self._filed[run_id] = report

    def remember_root(self, conversation_id: str, root: str) -> None:
        """Note which tree a spawned agent's thread belongs to."""
        self._dispatcher.remember_root(conversation_id, root)

    def unattended_turns(self, root: str) -> int:
        """Consecutive unattended turns this tree has taken."""
        return self._dispatcher.unattended_turns(root)

    def spend_budget(self, root: str) -> None:
        """Mark the tree's whole unattended-turn budget as used."""
        self._dispatcher.spend_budget(root)

    async def working_children(self, owner_id: str, conversation_id: str) -> list[SubagentRecord]:
        """The agents this thread spawned itself whose report is still to come, oldest first."""
        return await working_children(
            self._records,
            self._runs,
            conversation_id,
            owner_id,
            settling=self._settling,
            reports=self._ends_in_a_report,
        )

    def _ends_in_a_report(self, run: Run, row: SubagentRecord) -> bool:
        """Whether this agent's parent hears once this run is over, going by what it owes now."""
        if run.id in self._filed:
            return True
        return run.id not in self._dispatcher.standing and (
            row.status == "running" or not is_attended(run.kind)
        )

    async def may_end_unreported(self, owner_id: str, conversation_id: str, run_id: str) -> bool:
        """Whether this run of a spawned agent may end without a report, which then changes
        nothing its parent was told: its report stands, or it is still to come."""
        return run_id in self._dispatcher.standing or await self._waits(owner_id, conversation_id)

    async def _waits(self, owner_id: str, conversation_id: str) -> bool:
        """Whether an agent below this thread owes it a report, or one is in its inbox."""
        inbox = self._runs.inbox(conversation_id, owner_id)
        return any(m.source == "subagent" for m in inbox.deliverable()) or bool(
            await self.working_children(owner_id, conversation_id)
        )

    def observed(self, run: Run) -> None:
        """The sync half: the agent's report is on its way though its run has ended."""
        if run.conversation_id is not None and is_chat_turn(run.kind):
            self._settling.begin(run.conversation_id, run)

    async def settled(self, run: Run, _watched: bool) -> None:
        """A run reached terminal. If it was a spawned agent's turn, report it back."""
        unheard: SubagentRecord | None = None
        try:
            unheard = await self._report(run)
        except Exception:
            # A background task: one undelivered report must not take the dispatcher's other
            # hooks or the run's teardown with it.
            logger.exception("subagents: could not settle run %s", run.id)
        finally:
            _ = self._dispatcher.standing.pop(run.id, None)
            _ = self._filed.pop(run.id, None)
            if run.conversation_id is not None:
                self._settling.done(run.conversation_id, run.id)
        if unheard is not None:
            try:
                await self._release_parent(unheard)
            except Exception:
                logger.exception("subagents: could not check on the parent of %s", unheard.id)

    async def _release_parent(self, row: SubagentRecord) -> None:
        """Set going an agent that ended its turn to wait on this one, whose turn then ended
        with nothing to tell it, when no other agent's report will wake it."""
        thread, owner_id = row.parent_conversation_id, row.owner_id
        # Its own turn may be ending on the belief that this agent still worked.
        await self._settling.wait(thread)
        if self._runs.closing or await self.working_children(owner_id, thread):
            return
        parent = await self._records.by_child(thread)
        inbox = self._runs.inbox(thread, owner_id)
        if (
            parent is None
            or parent.status != "running"
            or thread in self._settling
            or thread in self._graced
            or self._runs.active_run_for(thread, owner_id) is not None
            or inbox.has_deliverable()
        ):
            return
        _ = inbox.enqueue(NOBODY_LEFT, source="system", notice="report-due")
        await self._dispatcher.dispatch(owner_id, thread)

    async def _report(self, run: Run) -> SubagentRecord | None:
        """Report how a spawned agent's turn ended to the thread that spawned it. Returns its
        row instead when the turn changed nothing that thread was told."""
        if run.conversation_id is None or not is_chat_turn(run.kind):
            return None
        # Before anything can fail: left behind, it would judge a later turn.
        cut_short = self._graced.pop(run.conversation_id, None)
        if run.stop_cause is StopCause.deleted:
            return None  # the thread that spawned it is being deleted, so nobody is told
        row = await self._records.by_child(run.conversation_id)
        if row is None or row.owner_id != run.owner_id:
            return None  # an ordinary thread, not one of ours
        filed = run.id in self._filed
        if not filed and await self._ends_unheard(run, row, reporting=cut_short is not None):
            return row
        outcome = await self._outcome(run, row.child_conversation_id)
        if cut_short is not None and run.status is not RunStatus.cancelled:
            outcome = _after_report_turn(outcome, cut_short, filed=filed)
        elif cut_short is None and self._owes_report_turn(run, row, outcome, filed=filed):
            if await self._wake_to_report(run, row, outcome):
                return None
            if self._runs.active_run_for(row.child_conversation_id, row.owner_id) is not None:
                # The operator's own message opened a turn first; what is owed after it is
                # `_after_the_operator`'s.
                return None
            fresh = await self._records.by_child(row.child_conversation_id)
            if fresh is not None and fresh.status == "cancelled":
                # Stopped before its report turn could open: the stop is the outcome.
                cause = self.stop_cause(row.child_conversation_id)
                outcome = _Outcome("cancelled", outcome.summary, outcome.error, cause=cause)
        await self._close(row, outcome, run)
        return None

    async def _ends_unheard(self, run: Run, row: SubagentRecord, *, reporting: bool) -> bool:
        """Whether an unreported turn leaves what the agent's parent was told as it is, with
        its row put right. ``reporting`` marks the short turn a limit-stopped agent gets."""
        stands = self._dispatcher.standing.get(run.id)
        if run.stop_cause is StopCause.shutdown:
            if stands is not None:
                await self._records.restore(row.id, stands)
            return True  # the next process tells the rest (`restarted`), as after a crash
        if is_attended(run.kind):
            await self._after_the_operator(run, row)
            return True
        if run.status is RunStatus.cancelled or reporting:
            return False
        if self._runs.active_run_for(row.child_conversation_id, row.owner_id) is not None:
            return True  # the operator is already writing to it; see `_after_the_operator`
        if status_of(run) in {"done", "stopped"} and await self._waits(
            row.owner_id, row.child_conversation_id
        ):
            if stands is not None:
                await self._records.owe_report(row.id)
            return True  # the report it waits for wakes it
        if stands is None:
            return False
        await self._records.restore(row.id, stands)
        return True

    async def _after_the_operator(self, run: Run, row: SubagentRecord) -> None:
        """Put right an agent the operator talked to in its own thread. Its parent hears
        nothing of that, but is still owed the report of work that was under way."""
        thread, owner_id = row.child_conversation_id, row.owner_id
        if self._runs.active_run_for(thread, owner_id) is not None:
            return
        waits = await self._waits(owner_id, thread)
        if row.status == "cancelled" and run.status is not RunStatus.cancelled:
            # The operator took a stopped agent up again, so what it spawned may reach it.
            await self._records.restore(
                row.id, "running" if waits else "stopped", replacing="cancelled"
            )
        elif row.status == "running" and not waits:
            _ = self._runs.inbox(thread, owner_id).enqueue(
                STILL_OWED, source="system", notice="report-due"
            )
            # Not awaited: the dispatch waits for this very report to settle.
            self._dispatcher.kick(owner_id, thread)

    async def restarted(self, before: datetime) -> None:
        """Report every agent whose work ended with an earlier process, at startup. One that
        waits on an agent below it is left open: that agent's report wakes it. A report filed
        before the process ended is handed over as it was."""
        for row in await self._records.standing():
            run = self._runs.active_run_for(row.child_conversation_id, row.owner_id)
            if run is not None and run.id == row.run_id and row.standing_status is not None:
                self._dispatcher.standing[run.id] = row.standing_status  # parked, now resumable
        rows = await self._records.stranded(before)
        waited_on = {row.parent_conversation_id for row in rows if row.standing_status is None}
        for stale in rows:
            try:
                await self._report_stranded(stale, waited_on)
            except Exception:
                logger.exception("subagents: could not report %s after a restart", stale.id)

    async def _report_stranded(self, stale: SubagentRecord, waited_on: set[str]) -> None:
        thread, owner_id = stale.child_conversation_id, stale.owner_id
        inbox = self._runs.inbox(thread, owner_id)
        # What waits in its inbox opens its next turn, which owes the report.
        resumes = inbox.has_deliverable() and not inbox.waiting_for_operator
        if (
            thread in self._settling
            or self._runs.active_run_for(thread, owner_id) is not None
            or stale.filed_status is None
            and (resumes or thread in waited_on or await self._waits(owner_id, thread))
        ):
            return
        # Read again: a restored inbox or park may have settled it since.
        row = await self._records.by_child(thread)
        if row is None or row.run_id != stale.run_id:
            return
        if row.filed_status is not None:
            filed = self._records.view(row).summary
            await self._close(row, _Outcome(row.filed_status, filed, None, filed=row.filed_status))
            return
        if row.status != "running":
            return
        if row.standing_status is not None:
            await self._records.restore(row.id, row.standing_status)
            return
        answer = await self._latest_answer(thread)
        inbox.note_stop(StopCause.restart)
        error = stopped_phrase(StopCause.restart)
        await self._close(row, _Outcome("stopped", answer, error, cause=StopCause.restart))

    async def stopped_idle(self, row: SubagentRecord, cause: StopCause) -> None:
        """Tell an agent's parent of a stop that found the agent with no run to end, and so
        no run whose end would tell it."""
        filed = row.status if row.status == "blocked" else None
        phrase = stopped_phrase(cause)
        await self._close(row, _Outcome("cancelled", None, phrase, cause=cause, filed=filed))

    async def _close(self, row: SubagentRecord, outcome: _Outcome, run: Run | None = None) -> None:
        """Hand an agent's outcome to the thread that spawned it and settle its row."""
        if outcome.status == "cancelled" and outcome.cause is not None:
            # The time stays: a run settles after its stop, when the operator may have taken
            # the agent up again and it may be launching agents that stop never meant.
            thread = row.child_conversation_id
            known = self._stops.get(thread)
            self._stops[thread] = _Stop(outcome.cause, known.asked if known is not None else None)
        if outcome.filed is not None and outcome.summary and outcome.status != "cancelled":
            # Before parking, which can outlast the time a shutdown gives this.
            try:
                await self._records.hold_report(
                    row.id, status=outcome.filed, summary=outcome.summary
                )
            except Exception:
                logger.exception("subagents: could not store the report of %s", row.id)
        parked = await self.park(row)
        if not row.parent_conversation_id:
            # Spawned from a run with no thread of its own.
            await self._settle(row, outcome, parked, run)
            return
        async with self._handing_back.holding(row.parent_conversation_id):
            others = await self.working_children(row.owner_id, row.parent_conversation_id)
            handle = row.handle or row.spec_name
            # Queued first: a process that dies in between tells the parent twice, not never.
            queued = await self._queue(
                row.owner_id,
                row.parent_conversation_id,
                report_text(
                    outcome.status,
                    handle,
                    row.spec_name,
                    outcome.summary,
                    outcome.error,
                    parked,
                    callsign=row.callsign,
                    agent_class=row.agent_class,
                    cause=outcome.cause,
                    filed=outcome.filed,
                    preview_chars=self._ctx.settings.tool_output_spill_chars,
                    working=[o.handle or o.spec_name for o in others if o.id != row.id],
                ),
                sender=handle,
            )
            await self._settle(row, outcome, parked, run)
            if run is not None:
                self._settling.done(row.child_conversation_id, run.id)
        if queued:
            await self._dispatcher.dispatch(row.owner_id, row.parent_conversation_id)

    async def _settle(
        self, row: SubagentRecord, outcome: _Outcome, parked: str | None, run: Run | None
    ) -> None:
        summary = outcome.summary
        metrics = run.metrics if run is not None else None
        try:
            await self._records.settle(
                row.id,
                status=outcome.status,
                summary=None if summary is None else _joined(summary, parked),
                error=outcome.error,
                context_used=getattr(metrics, "context_used", None) if metrics else None,
                context_window=run.context_window if run is not None else None,
            )
        except Exception:
            # Guarded alone: a write that outlasts SQLite's lock retries must not cost the parent
            # its report. The card stays wrong until a restart reports it again.
            logger.exception("subagents: could not close out %s", row.id)

    @staticmethod
    def _owes_report_turn(run: Run, row: SubagentRecord, outcome: _Outcome, *, filed: bool) -> bool:
        """Whether a limit cut this unattended agent off before it filed a report."""
        return (
            not filed
            and outcome.status == "stopped"
            and outcome.cause in _GRACED_CAUSES
            and not is_attended(run.kind)
            and row.status != "cancelled"
            and bool(row.parent_conversation_id)
        )

    async def _wake_to_report(self, run: Run, row: SubagentRecord, outcome: _Outcome) -> bool:
        """Give the agent one short turn to file its report; its end reports to the parent.
        False when the turn could not open, leaving the report to the caller."""
        conversation_id = row.child_conversation_id
        reason = run.detail or (outcome.cause.value if outcome.cause else "a limit")
        # The grace note says how the turn ended and what to do now; the generic stop
        # notice would add "check what they did before redoing them" to "don't continue".
        inbox = self._runs.inbox(conversation_id, row.owner_id)
        stop = inbox.take_stop()
        # Not queued: a wake that took the inbox first would open on it as an ordinary turn.
        note = QueuedMessage(
            id=uuid4().hex,
            text=GRACE_NOTE.format(reason=reason),
            queued_at=now_utc(),
            source="system",
            notice="report-due",
        )
        self._graced[conversation_id] = outcome
        opened = False
        try:
            opened = await self._dispatcher.open_report_turn(row.owner_id, conversation_id, note)
        finally:
            if not opened:
                _ = self._graced.pop(conversation_id, None)
        if opened:
            return True
        if stop is not None:
            # The agent's next turn, whenever it comes, is the first to hear of the stop.
            inbox.note_stop(stop.cause, stop.detail)
        return False

    async def _outcome(self, run: Run, conversation_id: str) -> _Outcome:
        """How the sub-agent's turn ended, and what it has to say.

        A filed report decides it, unless someone stopped the agent, which is then the outcome
        and the report its body. Without one, an agent that errored, was stopped or ended
        unreported still did work, so its last answer is handed over beside the failure.
        """
        filed = self._filed.get(run.id)
        if filed is not None and (
            run.status is not RunStatus.cancelled or run.stop_cause is StopCause.shutdown
        ):
            return _Outcome(filed.status, filed.text, None, filed=filed.status)
        if filed is not None:
            reason = stopped_phrase(run.stop_cause)
            return _Outcome(
                "cancelled", filed.text, reason, cause=run.stop_cause, filed=filed.status
            )
        answer = await self._latest_answer(conversation_id)
        if run.status is RunStatus.done:
            return _Outcome("failed", answer, NO_REPORT)
        reason = stopped_phrase(run.stop_cause)
        if run.error or run.detail:
            reason += f": {plain_error(run.error or run.detail or '').removeprefix('stopped: ')}"
        return _Outcome(
            status_of(run), answer, f"it did not finish: {reason}", cause=run.stop_cause
        )

    async def _latest_answer(self, conversation_id: str) -> str | None:
        try:
            return await self._conversations.latest_answer(conversation_id)
        except NotFoundError:
            return None

    async def park(self, row: SubagentRecord) -> str | None:
        """Commit the worktree a sub-agent was spawned into and say where it is, for its
        parent to review and merge. None for one that worked in its parent's files."""
        holder, delegation = split_workspace_key(row.workspace_key or "")
        worktrees = self._ctx.capabilities.get_optional(WorktreeManager)
        projects = self._ctx.capabilities.get_optional(ProjectStore)
        if (
            delegation is None
            or delegation != row.delegation_id
            or not row.project_id
            or worktrees is None
            or projects is None
        ):
            return None
        # What it left running writes into the worktree being committed, so its VM goes first.
        machines = self._ctx.capabilities.get_optional(ConversationMachines)
        if machines is not None and row.workspace_key:
            await machines.release(row.workspace_key)
        try:
            project = await projects.get(row.owner_id, row.project_id)
        except NotFoundError:
            return None
        try:
            changed = await worktrees.child_changes(
                project_id=row.project_id,
                root=Path(project.root_path),
                conversation_id=holder,
                delegation_id=delegation,
                base_ref=row.base_ref or branch_for(holder),
            )
        except WorktreeError:
            return None
        handle = row.handle or row.spec_name
        slug = (await projects.slugs(row.owner_id)).get(row.project_id, "")
        path = Place("worktrees", child_worktree_name(slug, handle)).path
        return parked_note(handle, path, child_branch_for(holder, delegation), changed)

    async def deliver(
        self,
        owner_id: str,
        conversation_id: str,
        text: str,
        *,
        source: MessageSource = "subagent",
        sender: str | None = None,
        ledger_prompt_message_id: str | None = None,
        ledger_thread: str | None = None,
    ) -> bool:
        """Put a report (``source="subagent"``) or another agent's message
        (``source="agent"``) from the agent ``sender`` names into a thread's inbox. False
        when the recipient is an agent that was stopped, which nothing wakes.

        ``ledger_prompt_message_id`` is the prompt of the sender's running turn in
        ``ledger_thread``'s ledger, which a wake this message causes files its changes under
        when the recipient files in that same thread."""
        queued = await self._queue(
            owner_id,
            conversation_id,
            text,
            source=source,
            sender=sender,
            ledger_prompt_message_id=ledger_prompt_message_id,
            ledger_thread=ledger_thread,
        )
        if queued:
            await self._dispatcher.dispatch(owner_id, conversation_id)
        return queued

    async def _queue(
        self,
        owner_id: str,
        conversation_id: str,
        text: str,
        *,
        source: MessageSource = "subagent",
        sender: str | None = None,
        ledger_prompt_message_id: str | None = None,
        ledger_thread: str | None = None,
    ) -> bool:
        """The half of :meth:`deliver` that starts no turn."""
        row = await self._records.by_child(conversation_id)
        if row is not None and row.status == "cancelled" and conversation_id in self._settling:
            # The operator may have taken it up again in the turn that just ended.
            await self._settling.wait(conversation_id)
            row = await self._records.by_child(conversation_id)
        parent = await self._dispatcher.parent_handle(row) if row is not None else None
        run = self._runs.active_run_for(conversation_id, owner_id)
        # A stopped agent in an attended run is one the operator took up again; any other run is
        # still being stopped.
        taken_up = run is not None and is_attended(run.kind)
        if row is not None and row.status == "cancelled" and not taken_up:
            return False
        _ = self._runs.inbox(conversation_id, owner_id).enqueue(
            text,
            source=source,
            sender=sender,
            ledger_prompt_message_id=ledger_prompt_message_id,
            ledger_thread=ledger_thread,
        )
        if (
            row is not None
            and run is not None
            and source == "agent"
            and sender == parent
            and self._dispatcher.standing.pop(run.id, None) is not None
        ):
            await self._records.owe_report(row.id)
        return True


def status_of(run: Run) -> str:
    if run.status is RunStatus.done:
        return "done"
    if run.status is RunStatus.cancelled:
        return "cancelled"
    # A run a limit ended is unfinished work the parent can continue, not a failure.
    recoverable = run.stop_cause in _CUT_OFF
    return "stopped" if run.status is RunStatus.blocked and recoverable else "failed"


def _after_report_turn(outcome: _Outcome, cut_short: _Outcome, *, filed: bool) -> _Outcome:
    """What the parent hears after a report turn: what the limit left when it filed
    nothing, and its report otherwise. A ``blocked`` one says what the limit left undone, so
    the limit stays the outcome."""
    if not filed:
        return cut_short
    if outcome.status == "blocked":
        return replace(outcome, status="stopped", cause=cut_short.cause)
    return outcome


#: How each ending that leaves partial work reads, which its parent can continue.
_CUT_OFF = {
    StopCause.time_limit: "stopped after going quiet too long",
    StopCause.turn_limit: "stopped at its turn limit",
    StopCause.restart: "stopped by a restart",
}


def _status_label(status: str, cause: StopCause | None, *, filed: str | None) -> str:
    if status not in {"cancelled", "stopped"}:
        return status
    after = f"after filing a {filed} report" if filed else "before filing a report"
    phrase = _CUT_OFF.get(cause) if status == "stopped" and cause is not None else None
    return f"{phrase or stopped_phrase(cause)}, {after}"


def _preview(summary: str, handle: str, limit: int) -> str:
    """A report over ``limit`` characters as its head and tail, with where to read it all."""
    shown = elide_middle_fenced(summary, limit)
    if shown == summary:
        return summary
    return (
        f"{shown}\n\n"
        + f"This report is long: read the full report with `agents_list` (name `{handle}`), "
        + "passing each page's `next_start` as `start` for the next."
    )


def _joined(summary: str, parked: str | None) -> str:
    return summary if parked is None else f"{summary}\n\n{parked}"


def parked_note(handle: str, path: str, branch: str, changed: MergeReport) -> str:
    """Where a sub-agent in a worktree of its own left its work, and what to do with it."""
    files = [*changed.files, *(f"{name} (deleted)" for name in changed.deleted)]
    listed = ", ".join(files[:_FILES_LISTED]) if files else "nothing"
    if len(files) > _FILES_LISTED:
        listed += f", and {len(files) - _FILES_LISTED} more"
    return (
        f"Its work is on branch `{branch}` in {path}, not merged. Changed: {listed}.\n"
        + "  help: review it there with the file tools and fix what needs fixing, then "
        + f"agents_merge `{handle}` to land it where you work, or agents_discard `{handle}` "
        + "to drop it"
    )


def _recovery(status: str, handle: str, cause: StopCause | None = None) -> list[str]:
    """What the parent can do next, for a report that did not end in finished work."""
    if status == "cancelled" and cause is StopCause.operator:
        return [OPERATOR_STOPPED]
    if status == "stopped":
        return [
            "its work is partial",
            f"continue it with `agents_message` to `{handle}`; it picks up where it stopped",
            "or take the work back and do it yourself",
        ]
    if status == "blocked":
        return [
            f"answer it with `agents_message` to `{handle}`; it picks up where it stopped",
            f"or `agents_stop` `{handle}` and take the work back",
        ]
    if status == "failed":
        return [
            "spawn a fresh agent with a narrower brief that avoids what broke",
            "or take the work back and do it yourself",
        ]
    return []


def report_text(
    status: str,
    handle: str,
    spec_name: str,
    summary: str | None,
    error: str | None,
    parked: str | None,
    *,
    callsign: str = "",
    agent_class: str = "",
    cause: StopCause | None = None,
    filed: str | None = None,
    preview_chars: int | None = None,
    working: Sequence[str] | None = None,
) -> str:
    """A sub-agent's hand-back as the launching model reads it: who, how it ended, what went
    wrong, its report, where its work is, what to do next, and which others still work.

    Named by handle, since several sub-agents may share a spec. Callsign and class follow
    (the operator may use either); the spec appears only when it differs from the handle.
    A stop is the heading alone, and its body is the report only when ``filed`` names the
    status the agent filed it with.
    """
    extras = [name for name in (designation(callsign, agent_class),) if name]
    if spec_name != handle:
        extras.append(spec_name)
    stopped = status in {"cancelled", "stopped"}
    parts = [report_heading(handle, extras, _status_label(status, cause, filed=filed))]
    if error and not stopped:
        parts.append(f"error: {error}")
    if summary:
        shown = summary if preview_chars is None else _preview(summary, handle, preview_chars)
        parts.append(shown if filed or not stopped else f"{STOPPED_LAST_REPLY}\n\n{shown}")
    if parked:
        parts.append(parked)
    hints = _recovery(status, handle, cause)
    if hints:
        parts.append("\n".join(f"  help: {hint}" for hint in hints))
    if working:
        listed = ", ".join(f"`{name}`" for name in working)
        parts.append(f"Still working when this was filed: {listed}.")
    elif working is not None:
        parts.append("None of your other agents is working.")
    return "\n\n".join(parts)
