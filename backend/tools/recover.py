"""The outermost toolset: an unexpected exception from a tool becomes a failure the model
reads and works around, instead of an error that ends the run.

Pydantic AI recovers only the exceptions it defines for the purpose. Anything else a tool
raises leaves ``agent.iter`` and stops the turn, losing the work in progress over what is
often one bad file path or one flaky service. Here such an exception is logged and
re-raised as ``ToolFailed``, which reports the failure to the model without spending the
tool's retry budget.

Each call also holds the run's keepalive. A tool that legitimately works for minutes
without streaming (a build, a VM bring-up) would otherwise look idle to the inactivity
watchdog; the per-call timeout bounds it instead.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import cast, override

from pydantic import JsonValue
from pydantic_ai import ApprovalRequired, CallDeferred, ModelRetry, RunContext, ToolFailed
from pydantic_ai.exceptions import (
    RunCancelled,
    SkipToolExecution,
    SkipToolValidation,
    SuspendedResponseExpired,
    ToolFailedError,
    ToolRetryError,
    UserError,
)
from pydantic_ai.toolsets import ToolsetTool, WrapperToolset
from pydantic_ai.workspaces import WorkspaceUnavailableError

from core.diagnostics import PLATFORM_CODE, UNAVAILABLE_CODE, render_tool_error
from core.exceptions import HephaestusError
from runs import served_timeout

from .deps import RunDeps
from .failures import WorkspaceFailure, withdrawn
from .spill import spill_large

logger = logging.getLogger(__name__)

#: Raised on purpose to steer the run: deferrals, retries, terminal failures already
#: worded for the model, and the library's own run-level stops. ``UserError`` is the
#: library refusing how it was wired, a bug that would fail every call alike, so it stays
#: fatal rather than becoming something the model is asked to work around. A model error
#: raised inside a tool is a sub-model's (a reviewer, a distiller), not the chat model's,
#: so it is contained like any other failure.
_PASS_THROUGH = (
    ApprovalRequired,
    CallDeferred,
    ModelRetry,
    ToolFailed,
    ToolFailedError,
    ToolRetryError,
    SkipToolExecution,
    SkipToolValidation,
    RunCancelled,
    SuspendedResponseExpired,
    UserError,
)


# Module-level so the prompt corpus (`devkit/prompts.py`) audits its wording.
NO_HOST_FALLBACK = "nothing runs on the operator's host in its place"


def describe_failure(name: str, error: Exception) -> str:
    """The model-facing text for an exception a tool did not handle itself.

    A workspace that cannot be reached is unavailable. A domain error is the environment's
    (a VM that is down, a service that is degraded) and carries its own hint. Anything else
    is a fault in the platform, marked as such so the operator sees it and the model does
    not keep retrying the same call.
    """
    if isinstance(error, WorkspaceFailure):
        return error.failure.message
    if isinstance(error, WorkspaceUnavailableError):
        return render_tool_error(
            f"{name} could not run",
            cause=str(error),
            hints=[
                NO_HOST_FALLBACK,
                "carry on without it, or tell the operator what is unavailable",
            ],
            code=UNAVAILABLE_CODE,
        )
    if isinstance(error, HephaestusError):
        return render_tool_error(
            f"{name} could not finish: {error}",
            hints=[error.hint] if error.hint else ["try another way to reach the same goal"],
        )
    return render_tool_error(
        f"{name} failed unexpectedly: {type(error).__name__}: {error}",
        cause="a fault in the platform, not in the arguments you passed",
        hints=[
            "try another tool or approach for this step",
            "if this step cannot be done another way, tell the operator what failed",
        ],
        code=PLATFORM_CODE,
    )


#: Headroom past a call's own timeout for the tool to stop its work and report.
_OWN_TIMEOUT_MARGIN_S = 60.0


def _call_limit(
    default: float | None, name: str, tool_args: dict[str, JsonValue]
) -> float | None:
    """The bound on one call: the default, or longer when the call asked for a longer
    timeout of its own, so the tool ends its work before this cancels it."""
    own = tool_args.get("timeout_seconds")
    # Only the shell's bare `timeout` is known to be seconds; an external tool's may not be.
    if own is None and name == "shell_run_command":
        own = tool_args.get("timeout")
    if default is None or isinstance(own, bool) or not isinstance(own, int | float):
        return default
    return max(default, float(own) + _OWN_TIMEOUT_MARGIN_S)


@dataclass
class RecoveringToolset(WrapperToolset[RunDeps]):
    #: Upper bound on one call, keepalive included; None leaves calls unbounded.
    call_timeout_s: float | None = None

    @override
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, JsonValue],
        ctx: RunContext[RunDeps],
        tool: ToolsetTool[RunDeps],
    ) -> object:
        limit = _call_limit(self.call_timeout_s, name, tool_args)
        deadline: asyncio.Timeout | None = None
        try:
            async with ctx.deps.run.keepalive(), served_timeout(limit) as deadline:
                result = cast(object, await self.wrapped.call_tool(name, tool_args, ctx, tool))
        except _PASS_THROUGH:
            raise
        except Exception as exc:
            if isinstance(exc, TimeoutError) and deadline is not None and deadline.expired():
                raise ToolFailed(
                    render_tool_error(
                        f"`{name}` hit the platform's {limit or 0:.0f}s per-call limit "
                        + "and was stopped",
                        cause="it may or may not have taken effect",
                        hints=[
                            "look before running it again",
                            "split the work into smaller calls, or run it in the background",
                        ],
                    )
                ) from exc
            if isinstance(exc, HephaestusError | WorkspaceUnavailableError):
                logger.warning("tool %s failed: %s", name, exc)
            else:
                logger.exception("tool %s raised", name)
            raise ToolFailed(describe_failure(name, exc)) from exc
        return await spill_large(ctx, name, result)


@dataclass
class TolerantTools(WrapperToolset[RunDeps]):
    """One category whose tool listing may fail (an MCP server that went down) without
    ending the run. The turn keeps the tools it was last offered, and a call to one fails as
    withdrawn: a tool missing from the list would read to the model as a name it got wrong.

    The state is per instance because the stack is built for each turn (``agent/engine.py``
    ``turn_agent``)."""

    #: The prefix the model sees this category's tools under.
    category: str = ""
    _offered: dict[str, ToolsetTool[RunDeps]] = field(
        default_factory=dict[str, ToolsetTool[RunDeps]], init=False
    )
    _gone: bool = field(default=False, init=False)

    @override
    async def get_tools(self, ctx: RunContext[RunDeps]) -> dict[str, ToolsetTool[RunDeps]]:
        try:
            tools = await self.wrapped.get_tools(ctx)
        except Exception:
            logger.warning("toolset %s could not list its tools", self.wrapped.id, exc_info=True)
            self._gone = True
            return self._offered
        self._gone = False
        self._offered = tools
        return tools

    @override
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, object],
        ctx: RunContext[RunDeps],
        tool: ToolsetTool[RunDeps],
    ) -> object:
        if self._gone:
            # Below the namespacing, so the name the model called is rebuilt.
            raise withdrawn(f"{self.category}_{name}" if self.category else name)
        return cast(object, await self.wrapped.call_tool(name, tool_args, ctx, tool))
