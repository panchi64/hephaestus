"""Stopping spawned agents: the cascade below a thread. ``_stop_record.py`` keeps who stopped what.

Private (the underscore keeps manifest discovery from taking it for a feature).
"""

from __future__ import annotations

import logging
from typing import override

from harness.manifest import HarnessContext
from models.subagent import SubagentRecord
from runs import RunRegistry
from runs.inbox import StopMark
from runs.stop import StopCause
from services.subagent_store import LIVE_STATUSES, SubagentStore
from services.subagents import Stopped, SubtreeStopper

from ._subagent_wake import SubagentWake
from ._worktree_parking import park_worktree

logger = logging.getLogger(__name__)


class SubagentStopper(SubtreeStopper):
    def __init__(
        self, ctx: HarnessContext, records: SubagentStore, wake: SubagentWake, runs: RunRegistry
    ) -> None:
        self._ctx: HarnessContext = ctx
        self._records: SubagentStore = records
        self._wake: SubagentWake = wake
        self._runs: RunRegistry = runs

    @override
    async def stop_below(self, owner_id: str, conversation_id: str) -> list[str]:
        """Stop every live agent below a thread, for the operator."""
        self._wake.stops.note_below(conversation_id, StopCause.operator)
        below = await self._records.descendants(conversation_id, owner_id)
        return await self._stop_live(owner_id, below, caller=conversation_id)

    @override
    async def stop_agent(self, owner_id: str, conversation_id: str) -> list[str]:
        """Stop one agent and every live one below it, for the operator."""
        row = await self._records.by_child(conversation_id)
        if row is None or row.owner_id != owner_id:
            return []
        below = await self._records.descendants(conversation_id, owner_id)
        return await self._stop_live(owner_id, [row, *below], caller=None)

    async def _stop_live(
        self, owner_id: str, below: list[SubagentRecord], *, caller: str | None
    ) -> list[str]:
        rows = [row for row in below if self._at_work(owner_id, row)]
        # A finished agent isn't stopped, so a report from below would wake it; its inbox
        # waits for the operator instead, unless the Stop turns out to stop nothing.
        stopping = {row.id for row in rows}
        held: list[tuple[str, StopMark]] = []
        for row in below:
            if row.id not in stopping:
                inbox = self._runs.inbox(row.child_conversation_id, owner_id)
                held.append((row.child_conversation_id, inbox.stop()))
        try:
            stopped = await self.stop_rows(owner_id, rows, StopCause.operator, caller=caller)
        except BaseException:
            self._release(owner_id, held)
            raise
        if not stopped.handles:
            self._release(owner_id, held)
        return stopped.handles

    async def stop_rows(
        self, owner_id: str, rows: list[SubagentRecord], cause: StopCause, *, caller: str | None
    ) -> Stopped:
        """Cancel each row with work under way, or above one that has, and the run on its thread."""
        stopping = self._with_work_under_way(owner_id, rows)
        told = {caller, *(each.child_conversation_id for each in stopping)}
        idle: dict[str, SubagentRecord] = {}
        # Marked before any cancel so the resulting reports don't wake an agent being stopped.
        for each in stopping:
            thread = each.child_conversation_id
            # One whose ended run is still being reported has its stop told by that report.
            if (
                each.status in LIVE_STATUSES
                and self._runs.active_run_for(thread, owner_id) is None
                and not self._wake.reporting(thread)
            ):
                idle[each.id] = each
            self._wake.stops.note(thread, cause)
            await self._records.settle(each.id, status="cancelled")
        for each in stopping:
            run = self._runs.active_run_for(each.child_conversation_id, owner_id)
            if run is not None and not run.is_terminal:
                _ = idle.pop(each.id, None)
                _ = await self._runs.cancel(run.id, cause=cause)
        left: list[str] = []
        # No run ends to park these or tell their parents. ``caller`` learns of a worktree from
        # the result, and a parent being stopped too hears nothing.
        for each in idle.values():
            if each.parent_conversation_id not in told:
                await self._wake.stopped_idle(each, cause)
                continue
            try:
                parked = await park_worktree(self._ctx, each)
            except Exception:
                logger.exception("subagents: could not park the worktree of %s", each.id)
                continue
            if parked is not None and each.parent_conversation_id == caller:
                left.append(parked)
        return Stopped([each.handle or each.spec_name for each in stopping], left)

    def _with_work_under_way(
        self, owner_id: str, rows: list[SubagentRecord]
    ) -> list[SubagentRecord]:
        """The rows still at work, and those above them."""
        # A stopped agent's report would wake a finished one above it. Any other finished agent
        # keeps the status it reported.
        by_thread = {row.child_conversation_id: row for row in rows}
        found: set[str] = set()
        for row in rows:
            at = row if self._at_work(owner_id, row) else None
            while at is not None and at.id not in found:
                found.add(at.id)
                at = by_thread.get(at.parent_conversation_id)
        return [row for row in rows if row.id in found]

    def _at_work(self, owner_id: str, row: SubagentRecord) -> bool:
        return (
            row.status in LIVE_STATUSES
            or self._runs.active_run_for(row.child_conversation_id, owner_id) is not None
        )

    def stopped_since(self, conversation_id: str, since: float) -> StopCause | None:
        """Who stopped this thread after ``since``, which a launch in flight would have missed."""
        return self._wake.stops.since(conversation_id, since)

    def _release(self, owner_id: str, held: list[tuple[str, StopMark]]) -> None:
        for conversation_id, mark in held:
            self._runs.inbox(conversation_id, owner_id).undo_stop(mark)
