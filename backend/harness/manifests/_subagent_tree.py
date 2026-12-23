"""Which agents of a delegation tree still have work under way.

Private (the underscore keeps manifest discovery from taking it for a feature).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Container
from typing import override

from models.subagent import SubagentRecord
from runs import Run, RunRegistry
from services.subagent_store import SubagentStore


class Settling(Container[str]):
    """The threads whose run has ended and whose report is not in yet. Nothing may start
    their next turn, or count them as finished, until it is."""

    def __init__(self) -> None:
        self._ending: dict[str, dict[str, tuple[Run, asyncio.Future[None]]]] = {}

    @override
    def __contains__(self, conversation_id: object, /) -> bool:
        return conversation_id in self._ending

    def begin(self, conversation_id: str, run: Run) -> None:
        ending = asyncio.get_running_loop().create_future()
        self._ending.setdefault(conversation_id, {})[run.id] = (run, ending)

    def done(self, conversation_id: str, run_id: str) -> None:
        """Safe to call twice, and for a run :meth:`begin` never saw."""
        runs = self._ending.get(conversation_id, {})
        _, ending = runs.pop(run_id, (None, None))
        if ending is not None and not ending.done():
            ending.set_result(None)
        if not runs:
            _ = self._ending.pop(conversation_id, None)

    def runs(self, conversation_id: str) -> list[Run]:
        return [run for run, _ in self._ending.get(conversation_id, {}).values()]

    async def wait(self, conversation_id: str) -> None:
        while runs := self._ending.get(conversation_id):
            _ = await asyncio.wait([ending for _, ending in runs.values()])


async def working_children(
    records: SubagentStore,
    runs: RunRegistry,
    conversation_id: str,
    owner_id: str,
    *,
    settling: Settling,
    reports: Callable[[Run, SubagentRecord], bool],
) -> list[SubagentRecord]:
    """The agents this thread spawned itself whose report is still to come, oldest first.

    Read off runs that are live or in ``settling``, since a stored ``running`` outlives a
    failed settle. ``reports`` says whether a run ends in a report: one that reads a note or
    talks with the operator may not. An agent whose row is open also counts while it waits on
    an agent below it, or on a delivery that has not opened its next turn."""
    tree = await records.tree_of(conversation_id, owner_id)
    checked: set[str] = set()

    def works(row: SubagentRecord) -> bool:
        if row.id in checked:  # rows that form a cycle
            return False
        checked.add(row.id)
        child = row.child_conversation_id
        active = runs.active_run_for(child, owner_id)
        turns = [*settling.runs(child), *([active] if active is not None else [])]
        return any(reports(run, row) for run in turns) or (
            row.status == "running"
            and (
                (not turns and runs.inbox(child, owner_id).has_deliverable())
                or any(works(below) for below in tree.children_of.get(child, ()))
            )
        )

    return [row for row in tree.children_of.get(conversation_id, ()) if works(row)]
