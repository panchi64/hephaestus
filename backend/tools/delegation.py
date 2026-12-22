"""Delegation tools in the `agents` category — spawning agents and working with the tree.

No tool here waits on another run. ``spawn`` returns once the agent's first turn is
submitted, and messages are queued or delivered by waking the recipient; results arrive as
wakes. So a parent can never block on its own child, whatever the endpoint queue holds.

The spawn tool's roster is generated per run, from the agents that run can see — built-ins,
the project's files and published stored agents — because that is where the model chooses.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import override

from pydantic_ai import FunctionToolset, ModelRetry, RunContext, Tool
from pydantic_ai.toolsets import ToolsetTool, WrapperToolset

from core.config import get_settings
from core.diagnostics import render_tool_error, suggest
from core.untrusted import elide_middle_fenced
from core.workspace_envelope import neutralized_tags
from services.agent_models import AgentModels, ChoosableModel
from services.agents import (
    AgentDefinition,
    AgentNameError,
    builtin_roster,
    delegable,
    describe_roster,
    normalize_agent_name,
)
from services.registry import ModelRegistry
from services.subagents import (
    ROOT_HANDLE,
    SubagentParent,
    SubagentUnavailableError,
    SubagentView,
)
from services.subagents.callsigns import class_display
from services.subagents.models import UnpickableModelError, is_pinned, offered, pick
from services.subagents.report import report_envelope
from tools.child_worktrees import discard_child, merge_child, worktree_paths
from tools.deps import RunDeps
from tools.describe import registered_tools
from tools.home import ledger_prompt, ledger_thread
from tools.project_agents import run_roster
from tools.subagent_access import delegation_failure, require_launcher

#: The spawn tool's name inside the category, before the prefix makes it ``agents_spawn``.
SPAWN_TOOL = "spawn"

#: The fewest words a task can say what to do, where to start and what done looks like in.
_MIN_TASK_WORDS = 15

_SPAWN_DOC = """Spawn an agent to do a self-contained piece of work on its own.

{roster}

It returns immediately, and each one's report reaches you as it finishes, so there is
nothing to poll for. Spawn as many as the work splits into, issuing the calls together,
carry on, and end your turn when nothing is left. Work of a couple of tool calls costs less
done yourself. It may do whatever you may.

`name` is your handle for it — the job, not the worker (`auth-route-reviewer`). `task` is
its first message and stands alone: the agent never sees this conversation, so say what to
do, where to start, and what a finished answer looks like.

`worktree` gives it its own branch and worktree of your project; its work waits there for
you to review and fix with the file tools, then `agents_merge` or discard. That worktree
lies outside your shell's reach, so a command that must run there, such as its tests, is
the agent's: message it to run one.

`model` runs it on another model. {models} Leave it unset unless the brief clearly calls
for a model the operator meant for such work: unset, it runs on its default. An agent the
operator pinned to a model always runs on that one.
"""

#: What a row says about its status, so neither a spawn nor a listing reads as something to
#: poll. ``running`` also covers an agent waiting on agents of its own, and ``blocked`` both a
#: blocked report and an approval park: the view tells neither pair apart.
_STATUS_DETAIL = {
    "queued": "Waiting for a free slot; it starts on its own, and its report will reach you.",
    "running": "At work on its task; its report will reach you.",
    "blocked": "Waiting on an answer: yours to its question, sent with `agents_message`, or "
    + "the operator's to an approval; its next report will reach you.",
    "stopped": "Stopped before finishing, so its work is partial; `agents_message` continues it.",
}

#: How much of a report that a later one replaced is read back.
_EARLIER_REPORT_CHARS = 2_000

#: The models sentence when nothing is offered, the static catalog's wording too.
_NO_MODELS = "Only the default is available."


def add_delegation_tools(toolset: FunctionToolset[RunDeps]) -> None:
    """Register the delegation tools on the `agents` category's toolset."""

    async def spawn(
        ctx: RunContext[RunDeps],
        name: str,
        agent_name: str,
        task: str,
        worktree: bool = False,
        model: str | None = None,
    ) -> dict[str, object]:
        launcher = require_launcher(ctx)
        try:
            name = normalize_agent_name(name)
        except AgentNameError as exc:
            raise ModelRetry(
                render_tool_error(
                    str(exc), hints=["name it for the job, like `helper-function-finder`"]
                )
            ) from exc
        roster = await run_roster(ctx)
        agent = roster.get(agent_name)
        if agent is None:
            close = suggest(agent_name, roster)
            raise ModelRetry(
                render_tool_error(
                    f"there is no agent called {agent_name!r}",
                    hints=[
                        *([close] if close else []),
                        f"choose one of: {', '.join(sorted(roster))}",
                    ],
                )
            )
        if len(task.split()) < _MIN_TASK_WORDS:
            raise ModelRetry(
                render_tool_error(
                    f"the task for `{name}` is too short to work from",
                    hints=[
                        "the agent never sees this conversation: say what to do, where to "
                        + "start (files, URLs, names), and what a finished answer looks like"
                    ],
                )
            )
        requested = await _requested_model(ctx, agent, model) if model is not None else None
        try:
            started = await launcher.launch(
                ctx.deps.owner_id,
                agent,
                task,
                handle=name,
                parent=_parent(ctx),
                worktree=worktree,
                model=requested,
            )
        except SubagentUnavailableError as exc:
            raise delegation_failure(exc) from exc
        view = await launcher.read(
            ctx.deps.owner_id, ctx.deps.conversation_id or "", started.handle
        )
        renamed = (
            ""
            if started.handle == name
            else f" Named `{started.handle}`, because `{name}` was taken in this tree."
        )
        return {
            "name": started.handle,
            "callsign": started.callsign,
            "class": class_display(started.agent_class),
            "agent_name": started.name,
            "detail": _STATUS_DETAIL["queued" if view.status == "queued" else "running"] + renamed,
        }

    spawn.__doc__ = spawn_description(delegable(builtin_roster()), _NO_MODELS)
    _ = toolset.add_function(spawn, name=SPAWN_TOOL)

    @toolset.tool(name="message")
    async def message(ctx: RunContext[RunDeps], to: str, text: str) -> dict[str, object]:
        """Message another agent of your tree: a handle or callsign from `agents_list`,
        `parent` for your spawner, or `main` for the top thread. It reaches a running agent at
        its next step and wakes an idle one. A spawned agent's own question for its parent
        travels as a `blocked` report instead, which wakes the parent with the question and
        the agent with the answer."""
        launcher = require_launcher(ctx)
        conversation_id = ctx.deps.conversation_id or ""
        try:
            label = await launcher.message(
                ctx.deps.owner_id,
                conversation_id,
                to,
                text,
                ledger_prompt_message_id=ledger_prompt(ctx.deps),
                ledger_thread=ledger_thread(ctx.deps),
            )
        except SubagentUnavailableError as exc:
            raise delegation_failure(exc) from exc
        return {"to": label}

    @toolset.tool(name="merge")
    async def merge(ctx: RunContext[RunDeps], name: str) -> dict[str, object]:
        """Land the work of an agent you spawned with `worktree` where you work. Review and
        fix it in its worktree with the file tools first. A clash changes nothing and names
        the files."""
        return await merge_child(ctx, name)

    @toolset.tool(name="discard")
    async def discard(ctx: RunContext[RunDeps], name: str) -> dict[str, object]:
        """Throw away the worktree and branch of an agent you spawned with `worktree`."""
        return await discard_child(ctx, name)

    @toolset.tool(name="list")
    async def list_agents(
        ctx: RunContext[RunDeps], name: str | None = None, start: int = 0
    ) -> dict[str, object]:
        """Lists the agents in this conversation's tree with their status, or, with `name`,
        one agent's status and full report, or its latest answer while it works, plus any
        earlier reports that one replaced. Reports arrive on their own; use this when the
        operator asks about an agent or you need a report again.

        Args:
            name: An agent's handle or callsign, for its report.
            start: Where to resume a long report: the `next_start` of the previous page.
        """
        launcher = require_launcher(ctx)
        conversation_id = ctx.deps.conversation_id or ""
        if name is not None:
            try:
                view = await launcher.read(ctx.deps.owner_id, conversation_id, name)
            except SubagentUnavailableError as exc:
                raise delegation_failure(exc) from exc
            return {
                **_paged(_read_out(view), start),
                **(_earlier(view) if start <= 0 else {}),
                **(await worktree_paths(ctx)).get(view.handle, {}),
            }
        views = await launcher.tree(ctx.deps.owner_id, conversation_id)
        handles = {view.conversation_id: view.handle for view in views}
        opened = await worktree_paths(ctx)
        return {
            "you": handles.get(conversation_id, ROOT_HANDLE),
            "agents": [
                {
                    "name": view.handle,
                    "callsign": view.callsign,
                    "class": class_display(view.agent_class),
                    "agent_name": view.name,
                    "model": view.model_label,
                    "parent": handles.get(view.parent_conversation_id, ROOT_HANDLE),
                    "task": view.task,
                    "status": view.status,
                    **_live(view),
                    **opened.get(view.handle, {}),
                }
                for view in views
            ],
        }

    @toolset.tool(name="stop")
    async def stop(ctx: RunContext[RunDeps], name: str) -> dict[str, object]:
        """Stop an agent you spawned, or one below it, and everything it spawned.
        One stopped mid-turn still sends you a report saying so, with any it filed first and
        where a worktree agent's work was left. For one that was blocked or waiting, this
        result is the whole story, with `left` saying where its worktree is."""
        launcher = require_launcher(ctx)
        try:
            stopped = await launcher.stop(ctx.deps.owner_id, ctx.deps.conversation_id or "", name)
        except SubagentUnavailableError as exc:
            raise delegation_failure(exc) from exc
        return {"stopped": stopped.handles, **({"left": stopped.left} if stopped.left else {})}


def spawn_description(roster: Mapping[str, AgentDefinition], models: str) -> str:
    """What the model is told it may spawn, for one roster and one sentence of models."""
    return _SPAWN_DOC.format(roster=describe_roster(roster), models=models)


async def _models_sentence(ctx: RunContext[RunDeps]) -> str:
    """The models the operator lets this run choose for an agent, with what each is for."""
    registry = ctx.deps.caps.get_optional(ModelRegistry)
    settings = ctx.deps.caps.get_optional(AgentModels)
    if registry is None or settings is None:
        return _NO_MODELS
    offers = await offered(registry, settings, ctx.deps.owner_id)
    if not offers:
        return _NO_MODELS
    listed = "; ".join(
        f"`{offer.id}`" + (f" ({offer.entry.note})" if offer.entry.note else "") for offer in offers
    )
    return f"It picks from: {listed}."


@dataclass
class ProjectRoster(WrapperToolset[RunDeps]):
    """The `agents` category, with the spawn tool described against the roster of the run
    reading it. Only the description moves; the name and schema are the same for every
    run, which keeps the static catalog honest."""

    @property
    @override
    def id(self) -> str:
        return "agents"

    @property
    def tools(self) -> Mapping[str, Tool[RunDeps]]:
        """The static registry the settings catalog enumerates."""
        return registered_tools(self.wrapped)

    @override
    async def get_tools(self, ctx: RunContext[RunDeps]) -> dict[str, ToolsetTool[RunDeps]]:
        tools = await super().get_tools(ctx)
        tool = tools.get(SPAWN_TOOL)
        if tool is None:
            return tools
        roster, models = await asyncio.gather(run_roster(ctx), _models_sentence(ctx))
        described = spawn_description(roster, models)
        if described == tool.tool_def.description:
            # Identical object, so the request's prefix stays byte-for-byte stable.
            return tools
        return {
            **tools,
            SPAWN_TOOL: replace(tool, tool_def=replace(tool.tool_def, description=described)),
        }


def _paged(out: dict[str, object], start: int) -> dict[str, object]:
    """One page of the report (or of a running agent's latest answer), sized to stay under
    the tool-output spill so the whole of it reaches the model; ``next_start`` is there
    while more remains."""
    key = "report" if "report" in out else "partial_answer"
    report = out.get(key)
    page = get_settings().tool_output_spill_chars // 2
    if not isinstance(report, str) or (start <= 0 and len(report) <= page):
        return out
    start = max(start, 0)
    end = _page_end(report, start, page)
    paged = {**out, key: report[start:end], "report_length": len(report)}
    if end < len(report):
        paged["next_start"] = end
    return paged


def _page_end(report: str, start: int, page: int) -> int:
    """Where a page of ``report`` from ``start`` ends: at a line break outside any untrusted
    fence the report quotes, so no page opens inside one; a hard cut when there is none."""
    end = start + page
    if end >= len(report):
        return len(report)
    cut = report.rfind("\n", start, end)
    while cut > start:
        head = report[:cut]
        if head.count('<untrusted id="') <= head.count('</untrusted id="'):
            return cut + 1
        cut = report.rfind("\n", start, head.rfind('<untrusted id="'))
    return end


def _live(view: SubagentView) -> dict[str, object]:
    detail = _STATUS_DETAIL.get(view.status)
    return {} if detail is None else {"detail": detail}


def _earlier(view: SubagentView) -> dict[str, object]:
    """The reports the current one replaced, newest first and shortened."""
    if not view.earlier_reports:
        return {}
    return {
        "earlier_reports": [
            report_envelope(elide_middle_fenced(report, _EARLIER_REPORT_CHARS))
            for report in view.earlier_reports
        ]
    }


def _read_out(view: SubagentView) -> dict[str, object]:
    """One agent's row. What an agent handed back comes in the envelope a delivered report
    does, whatever its status; an answer it has not handed back is labelled unfinished."""
    out: dict[str, object] = {
        "name": view.handle,
        "callsign": view.callsign,
        "class": class_display(view.agent_class),
        "agent_name": view.name,
        "model": view.model_label,
        "status": view.status,
        **_live(view),
    }
    if view.summary:
        out["report"] = report_envelope(view.summary)
    elif view.latest_answer:
        out["partial_answer"] = neutralized_tags(view.latest_answer)
    out["error"] = view.error
    return out


async def _requested_model(
    ctx: RunContext[RunDeps], agent: AgentDefinition, model: str
) -> ChoosableModel:
    """The choosable entry ``model`` names, or a retry saying why it can't be used."""
    registry = ctx.deps.caps.get_optional(ModelRegistry)
    settings = ctx.deps.caps.get_optional(AgentModels)
    offers = (
        None
        if registry is None or settings is None or is_pinned(agent)
        else await offered(registry, settings, ctx.deps.owner_id)
    )
    try:
        return pick(agent, model, offers)
    except UnpickableModelError as exc:
        raise ModelRetry(render_tool_error(exc.problem, hints=[exc.hint])) from exc


def _parent(ctx: RunContext[RunDeps]) -> SubagentParent:
    """What the spawning thread hands the agent: its project, its level as a ceiling, and
    the workspace key that decides which files it works in."""
    return SubagentParent(
        conversation_id=ctx.deps.conversation_id,
        project_id=ctx.deps.project_id,
        worktree=ctx.deps.worktree,
        permission=ctx.deps.permission,
        workspace_key=ctx.deps.workspace_key,
        run_id=ctx.deps.run.id,
        ledger_prompt_message_id=ledger_prompt(ctx.deps),
    )
