"""The `agents` category — delegating to agents (``tools/delegation.py``).

The agent drafts a new agent definition as a file in ``~/drafts/agents`` for the operator
to publish (``services/agents/drafts.py``); there is no tool for it.
"""

from __future__ import annotations

from pydantic_ai import AbstractToolset, FunctionToolset

from .delegation import ProjectRoster, add_delegation_tools
from .deps import RunDeps


def agents_toolset() -> AbstractToolset[RunDeps]:
    toolset = FunctionToolset[RunDeps]()
    add_delegation_tools(toolset)
    return ProjectRoster(toolset)
