"""Which agents of a delegation tree still have work under way.

Private (the underscore keeps manifest discovery from taking it for a feature).
"""

from __future__ import annotations

from collections.abc import Container

from models.subagent import SubagentRecord
from runs import RunRegistry
from services.subagent_store import SubagentStore


async def working_children(
    records: SubagentStore,
    runs: RunRegistry,
    conversation_id: str,
    owner_id: str,
    *,
    settling: Container[str],
) ->list[SubagentRecord]:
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
