"""Stopping spawned agents: the cascade below a thread. ``SubagentWake`` keeps who stopped what.

Private (the underscore keeps manifest discovery from taking it for a feature).
"""

from __future__ import annotations

import logging
from typing import override

from models.subagent import SubagentRecord
from runs import RunRegistry
from runs.inbox import StopMark
from runs.stop import StopCause
from services.subagent_store import LIVE_STATUSES, SubagentStore
from services.subagents import Stopped, SubtreeStopper

from ._subagent_wake import SubagentWake

logger = logging.getLogger(__name__)


class SubagentStopper(SubtreeStopper):
    def __init__(self, records: SubagentStore, wake: SubagentWake, runs: RunRegistry) -> None:
        self._records: SubagentStore = records
        self._wake: SubagentWake = wake
        self._runs: RunRegistry = runs

    @override
    async def stop_below(self, owner_id: str, conversation_id: str) -> list[str]:
        """Stop every live agent below a thread, for the operator."""
        self._wake.note_stop_below(conversation_id, StopCause.operator)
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
        rows = [
            row
            for row in below
            if row.status in LIVE_STATUSES
            or self._runs.active_run_for(row.child_conversation_id, owner_id) is not None
        ]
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
        """Cancel each row and the run on its thread.

        A live row with no run left (blocked on an answer, or waiting on agents of its own)
        counts as stopped: settling it is what stops it. No run ends to park its worktree or
        tell its parent, so both are done here. A parent that is ``caller`` learns of the
        worktree from the result instead, and one being stopped too hears nothing."""
        stopped: set[str] = set()
        idle: list[SubagentRecord] = []
        told = {caller, *(each.child_conversation_id for each in rows)}
        # Marked before any cancel so the resulting reports don't wake an agent being stopped.
        for each in rows:
            self._wake.note_stop(each.child_conversation_id, cause)
            await self._records.settle(each.id, status="cancelled")
        for each in rows:
            run = self._runs.active_run_for(each.child_conversation_id, owner_id)
            if run is None or run.is_terminal:
                if run is None and each.status in LIVE_STATUSES:
                    stopped.add(each.id)
                    idle.append(each)
                continue
            if await self._runs.cancel(run.id, cause=cause):
                stopped.add(each.id)
        left: list[str] = []
        for each in idle:
            if each.parent_conversation_id not in told:
                await self._wake.stopped_idle(each, cause)
                continue
            try:
                parked = await self._wake.park(each)
            except Exception:
                logger.exception("subagents: could not park the worktree of %s", each.id)
                continue
            if parked is not None and each.parent_conversation_id == caller:
                left.append(parked)
        return Stopped([each.handle or each.spec_name for each in rows if each.id in stopped], left)

    def stopped_since(self, conversation_id: str, since: float) -> StopCause | None:
        """Who stopped this thread after ``since``, which a launch in flight would have missed."""
        return self._wake.stopped_since(conversation_id, since)

    def _release(self, owner_id: str, held: list[tuple[str, StopMark]]) -> None:
        for conversation_id, mark in held:
            self._runs.inbox(conversation_id, owner_id).undo_stop(mark)
