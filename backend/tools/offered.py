"""Which tools a run's agent is offered, and so may call."""

from __future__ import annotations

from services.tool_policy import permission_disabled_tools

from .deps import RunDeps
from .report import REPORT_TOOL


def is_offered(name: str, deps: RunDeps, level_withheld: frozenset[str] | None = None) -> bool:
    """Whether the run behind ``deps`` is offered the tool named ``name``.

    Args:
        name: The namespaced ``category_tool`` name.
        deps: The run's dependencies.
        level_withheld: ``permission_disabled_tools(deps.permission)``, for a caller asking
            about many tools at once. The level can move inside a turn, so never keep it
            across model requests.

    Returns:
        False when the turn's disabled set, the agent's tool access or the live permission
        level withholds the tool.
    """
    if name == REPORT_TOOL:
        # No setting or level may take away how a spawned agent finishes.
        return deps.reports_to_parent
    if level_withheld is None:
        level_withheld = permission_disabled_tools(deps.permission)
    return (
        name not in deps.disabled_tools
        and deps.tool_access.permits(name)
        and name not in level_withheld
    )
