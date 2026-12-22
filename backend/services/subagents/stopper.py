"""The seam routes use to stop a thread's sub-agents, declared where both can name it."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Stopped:
    """What stopping some agents did."""

    #: The handles of the agents stopped.
    handles: list[str] = field(default_factory=list)
    #: Where the caller's own agents left worktrees, for those whose stop sends no report.
    left: list[str] = field(default_factory=list)


class SubtreeStopper(Protocol):
    """Stops live agents on the operator's behalf."""

    async def stop_below(self, owner_id: str, conversation_id: str) -> list[str]:
        """Mark each live agent below ``conversation_id`` cancelled, then cancel its run
        with the operator as the cause. Returns the handles of the runs that were stopped."""
        ...

    async def stop_agent(self, owner_id: str, conversation_id: str) -> list[str]:
        """Stop the agent whose thread this is and every live one below it, telling its
        parent. Returns the handles stopped; none when nothing there was live."""
        ...
