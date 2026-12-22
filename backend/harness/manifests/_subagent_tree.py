"""Which agents of a delegation tree still have work under way.

Private (the underscore keeps manifest discovery from taking it for a feature).
"""

from __future__ import annotations

import asyncio
from collections.abc import Container
from typing import override

from models.subagent import SubagentRecord
from runs import RunRegistry
from services.subagent_store import SubagentStore


class Settling(Container[str]):
    """The threads whose run has ended and whose report is not in yet. Nothing may start
    their next turn, or count them as finished, until it is."""

    def __init__(self) -> None:
        self._ending: dict[str, dict[str, asyncio.Future[None]]] = {}

    @override
    def __contains__(self, conversation_id: object, /) -> bool:
        return conversation_id in self._ending

    def begin(self, conversation_id: str, run_id: str) -> None:
        ending = asyncio.get_running_loop().create_future()
        self._ending.setdefault(conversation_id, {})[run_id] = ending

    def done(self, conversation_id: str, run_id: str) -> None:
        """Safe to call twice, and for a run :meth:`begin` never saw."""
        runs = self._ending.get(conversation_id, {})
        ending = runs.pop(run_id, None)
        if ending is not None and not ending.done():
            ending.set_result(None)
        if not runs:
            _ = self._ending.pop(conversation_id, None)

    async def wait(self, conversation_id: str) -> None:
        while ending := self._ending.get(conversation_id):
            _ = await asyncio.wait(list(ending.values()))


async def working_children(
    records: SubagentStore,
    runs: RunRegistry,
    conversation_id: str,
    owner_id: str,
    *,
    settling: Container[str],
) -> list[SubagentRecord]:
    """The agents this thread spawned itself whose report is still to come, oldest first.

    Read off live runs, since a stored ``running`` outlives a failed settle. An agent with no
    run also counts while its row is open and it waits on something: an agent below it, or a
    delivery that has not opened its next turn. ``settling`` holds the threads whose run has
    ended and whose report is on its way."""
    working: list[SubagentRecord] = []
    for row in reversed(await records.children(conversation_id, owner_id)):
        child = row.child_conversation_id
        if (
            child in settling
            or runs.active_run_for(child, owner_id) is not None
            or row.status == "running"
            and (
                runs.inbox(child, owner_id).has_deliverable()
                or await working_children(records, runs, child, owner_id, settling=settling)
            )
        ):
            working.append(row)
    return working
