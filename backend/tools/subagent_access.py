"""The delegation seam as a tool reaches it: the launcher, and its errors as tool failures."""

from __future__ import annotations

from pydantic_ai import ModelRetry, RunContext, ToolFailed

from core.diagnostics import render_tool_error
from services.subagents import SubagentLauncher, SubagentUnavailableError

from .deps import RunDeps
from .failures import failed, refused, unavailable

NO_DELEGATION = "delegation is unavailable in this deployment"
NO_DELEGATION_HINT = (
    "no agent can be spawned, messaged or reported to here; do the work yourself and give "
    + "what you found as your final answer"
)


def require_launcher(ctx: RunContext[RunDeps]) -> SubagentLauncher:
    launcher = ctx.deps.caps.get_optional(SubagentLauncher)
    if launcher is None:
        raise unavailable(NO_DELEGATION, hints=[NO_DELEGATION_HINT])
    return launcher


def delegation_failure(exc: SubagentUnavailableError) -> ModelRetry | ToolFailed:
    """What a tool raises for ``exc``: a retry only when other arguments would succeed."""
    if exc.kind == "retry":
        return ModelRetry(render_tool_error(exc.what, cause=exc.cause, hints=exc.hints))
    build = {"refused": refused, "unavailable": unavailable, "failed": failed}[exc.kind]
    return build(exc.what, cause=exc.cause, hints=exc.hints)
