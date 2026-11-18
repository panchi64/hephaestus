"""`run_workspace(ctx)` — the workspace resolver, as a tool sees it.

`services/workspace.py` holds the resolution; this is the half that reads it off
`RunDeps` and the capability bag, so a tool asks one question and gets one answer rather
than each reaching for the scratch folders and branching on the binding itself. Two
spellings, one answer: tools hold a `RunContext`, and the approval gate — which has to
resolve the workspace *before* any tool has run, to judge a command's paths against the
directory it will actually run in — holds only the run's deps.

The answer is memoised **on the run's own deps**, not in a module-level cache: a code
turn's first call does real work (`git worktree add`, a branch checkout) and a turn makes
many file-tool calls, but the memo must die with the run rather than outlive it in a
global. Only a successful resolution is kept — a project that failed to open may open on
the next call, and the failure path costs nothing to retry.
"""

from __future__ import annotations

from dataclasses import replace

from pydantic_ai import RunContext, ToolFailed

from core.diagnostics import UNAVAILABLE_CODE, render_tool_error
from services.home.paths import Place
from services.home.scratch import ScratchDirs
from services.home.table import child_worktree_name
from services.projects.store import ProjectStore
from services.projects.worktree import WorktreeManager
from services.subagent_store import SubagentStore
from services.workspace import DELEGATION_SEP, RunWorkspace, resolve_workspace

from .deps import RunDeps

# Module-level so the prompt corpus (`devkit/prompts.py`) audits their wording.
NO_WORKSPACE = render_tool_error(
    "your computer is unavailable right now",
    cause="no runtime is configured, so files cannot be read or written",
    hints=[
        "nothing runs on the operator's host instead",
        "tell the operator your computer is unavailable",
    ],
    code=UNAVAILABLE_CODE,
)

NO_PROJECT = render_tool_error(
    "this conversation has no project workspace",
    cause="its project is missing, or its folder or git worktree could not be opened",
    hints=["ask the operator to check the project"],
    code=UNAVAILABLE_CODE,
)

NOT_IN_VM = render_tool_error(
    "this command was not run: your computer is unavailable right now",
    cause="commands run only in your computer, never on the operator's host",
    hints=["tell the operator your computer is unavailable"],
    code=UNAVAILABLE_CODE,
)


async def run_workspace(ctx: RunContext[RunDeps]) -> RunWorkspace | None:
    """Where this run's file work happens, or None when it has nowhere to work.

    The tool-facing spelling of :func:`resolve_run_workspace` — a tool holds a
    ``RunContext``, and unwrapping it at each call site would be one more thing to get
    right in twenty places.
    """
    return await resolve_run_workspace(ctx.deps)


async def resolve_run_workspace(deps: RunDeps) -> RunWorkspace | None:
    """The same answer, for a caller that has the run's deps but no ``RunContext``.

    The approval gate is that caller (``agent/gating.py``): it judges a deferred shell
    command *before* any tool has run, so reading the memo alone would find it empty and
    measure the first command of a turn against no workspace at all. It has to be able to
    resolve one, and it has to get the identical answer the tool will — the memo below is
    what guarantees the second half.

    None is the degrade signal every caller already knows how to handle: no scratch
    configured, a worktree with no project bound. A busy worktree raises
    instead — the operator has to be told, not quietly given a different filesystem.
    """
    if deps.workspace is not None:
        return deps.workspace

    workspace = await resolve_workspace(
        project_id=deps.project_id,
        worktree=deps.worktree,
        conversation_id=deps.conversation_id,
        workspace_key=deps.workspace_key,
        owner_id=deps.owner_id,
        scratch=deps.caps.get_optional(ScratchDirs),
        projects=deps.caps.get_optional(ProjectStore),
        worktrees=deps.caps.get_optional(WorktreeManager),
    )
    if workspace is not None and (name := await _delegate_worktree_name(deps)) is not None:
        workspace = replace(workspace, home_path=Place("worktrees", name).path)
    deps.workspace = workspace
    return workspace


async def _delegate_worktree_name(deps: RunDeps) -> str | None:
    """A sub-agent's own worktree under the name its parent's home gives it, so the path it
    reports is one its parent can open."""
    if not (deps.worktree and deps.project_id and DELEGATION_SEP in deps.workspace_key):
        return None
    projects = deps.caps.get_optional(ProjectStore)
    records = deps.caps.get_optional(SubagentStore)
    if projects is None or records is None or not deps.conversation_id:
        return None
    record = await records.by_child(deps.conversation_id)
    slug = (await projects.slugs(deps.owner_id)).get(deps.project_id)
    if record is None or not slug:
        return None
    return child_worktree_name(slug, record.handle or record.spec_name)


def no_workspace(deps: RunDeps) -> ToolFailed:
    """The failure for a run with nowhere to work, worded for the place it works in."""
    return ToolFailed(NO_PROJECT if deps.project_id is not None else NO_WORKSPACE)


def not_in_vm() -> ToolFailed:
    """The failure for a command that would run anywhere but the conversation's VM."""
    return ToolFailed(NOT_IN_VM)
