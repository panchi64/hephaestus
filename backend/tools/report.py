"""The `subagent` category: the one tool a spawned agent ends its work with.

A spawned agent's report is the only thing that survives it, so it travels as a tool call
with a status rather than as whatever the agent happened to say last. Its parent learns
whether the work is done, waiting on an answer, or given up, without reading it out of
prose. Offered only in a thread another agent spawned (`toolsets._enabled_gate`), and kept
out of the dormant `agents` category, since an agent that had to search for the way to
finish would sometimes not find it.
"""

from __future__ import annotations

from typing import Literal

from pydantic_ai import AbstractToolset, FunctionToolset, ModelRetry, RunContext, ToolFailed
from pydantic_ai.messages import ModelResponse, ToolCallPart

from core.diagnostics import render_tool_error
from runs.lanes import is_attended
from services.subagents import FiledReport, SubagentLauncher, SubagentUnavailableError

from .deps import RunDeps
from .failures import refused
from .subagent_access import delegation_failure, require_launcher

#: The tool's namespaced name, which the enabled gate offers to spawned threads alone.
REPORT_TOOL = "subagent_report"


def report_filed() -> ToolFailed:
    """What a call beside or after a report fails with: the report is the turn's last act."""
    return refused(
        "it did not run: a report ends the turn, and this call came with or after yours",
        hints=["call what the work still needs before the report"],
    )


def _still_working(handles: list[str]) -> ModelRetry:
    named = ", ".join(f"`{handle}`" for handle in handles)
    return ModelRetry(
        render_tool_error(
            f"the task is not done: agents you spawned are still working ({named})",
            hints=[
                "to wait for them, end your turn without a report; their reports wake you",
                "or stop what you no longer need with `agents_stop`, then report",
            ],
        )
    )


def beside_a_report(ctx: RunContext[RunDeps]) -> bool:
    """Whether the response this call came in also calls `subagent_report`, in a spawned
    thread. Its siblings never run, whatever order the library runs them in."""
    if not ctx.deps.reports_to_parent:
        return False
    response = next((m for m in reversed(ctx.messages) if isinstance(m, ModelResponse)), None)
    return response is not None and any(
        isinstance(part, ToolCallPart) and part.tool_name == REPORT_TOOL for part in response.parts
    )


def report_toolset() -> AbstractToolset[RunDeps]:
    toolset = FunctionToolset[RunDeps]()

    @toolset.tool
    async def report(
        ctx: RunContext[RunDeps],
        status: Literal["done", "blocked", "failed"],
        report: str,
    ) -> dict[str, object]:
        """Hand your report to the agent that spawned you. This is your last action: call
        it once, when the work is over; once it is filed, your turn is over.

        `status` is `done` when the task is finished, `blocked` when you need an answer or
        a decision before you can go on (your parent's reply wakes you where you stopped),
        and `failed` when you tried the safe routes and the task cannot be done as briefed.

        `report` is everything your parent needs, because nothing else from this thread
        reaches it: the result first, then how you checked it, what you could not do, and
        anything it would be wrong to assume. For `blocked`, end with the exact question.
        For `failed`, say what broke and what you tried.
        """
        if ctx.deps.reported:
            raise report_filed()
        text = report.strip()
        if not text:
            raise ModelRetry(
                render_tool_error(
                    "the report is empty",
                    hints=["write what you found or did; your parent sees nothing else"],
                )
            )
        launcher = require_launcher(ctx)
        # Claimed before the await, so parallel calls in one response cannot both file.
        ctx.deps.reported = True
        parent: str | None = None
        conversation_id = ctx.deps.conversation_id or ""
        try:
            if status == "done":
                working = await launcher.working_children(ctx.deps.owner_id, conversation_id)
                if working:
                    raise _still_working([view.handle for view in working])
            parent = await launcher.file_report(
                ctx.deps.owner_id,
                conversation_id,
                ctx.deps.run.id,
                FiledReport(status=status, text=text),
            )
        except SubagentUnavailableError as exc:
            raise delegation_failure(exc) from exc
        finally:
            ctx.deps.reported = parent is not None
        return {
            "to": parent,
            "detail": "It reaches them when this turn ends; nobody reads this thread.",
        }

    return toolset


async def require_report[OutputT](ctx: RunContext[RunDeps], output: OutputT) -> OutputT:
    """Send a spawned agent's final answer back, once a turn, when it has not reported.

    Only an unattended turn is held to it: when the operator is typing in the agent's
    thread, they are the one reading its answers. So is no turn that changes nothing its
    parent was told (`SubagentLauncher.may_end_unreported`). A second answer without a report
    stands, and the parent is told the agent ended without reporting.
    """
    deps = ctx.deps
    if (
        not isinstance(output, str)
        or not deps.reports_to_parent
        or deps.reported
        or deps.report_reminded
        or is_attended(deps.run.kind)
    ):
        return output
    launcher = deps.caps.get_optional(SubagentLauncher)
    if launcher is not None and await launcher.may_end_unreported(
        deps.owner_id, deps.conversation_id or "", deps.run.id
    ):
        return output
    deps.report_reminded = True
    raise ModelRetry(
        render_tool_error(
            f"you ended your turn without calling `{REPORT_TOOL}`",
            cause="your parent only receives what that tool carries",
            hints=[
                f"call `{REPORT_TOOL}` with `done`, `blocked` or `failed` and your full "
                + "report, then end your turn",
            ],
        )
    )
