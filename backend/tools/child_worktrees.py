"""Landing the work of a sub-agent spawned into a worktree of its own.

The sub-agent's branch waits until the agent that spawned it decides. Merging lands it
where that agent works: a git merge into its own worktree, or, when it works in the
project folder, the sub-agent's changes applied there as file changes, recorded like
any other write so the operator can put them back.
"""

from __future__ import annotations

from pathlib import Path

from pydantic_ai import RunContext

from core.fork import MergeReport
from services.home.paths import Place
from services.home.table import child_worktree_name
from services.projects.repo import WorktreeError
from services.projects.store import ProjectStore
from services.projects.worktree import WorktreeBusyError, WorktreeManager
from services.subagent_store import SubagentStore
from services.subagents import ChildWorktree, SubagentLauncher, SubagentUnavailableError
from services.subagents.launcher import BranchState

from .deps import RunDeps
from .failures import failed, refused, unavailable
from .home import change_log, checkpoint, resolve_run_home
from .subagent_access import delegation_failure, require_launcher
from .workspace import resolve_run_workspace


async def worktree_paths(ctx: RunContext[RunDeps]) -> dict[str, dict[str, str]]:
    """Each open worktree of a sub-agent this thread spawned, by handle: its path in the
    home and its branch."""
    launcher = ctx.deps.caps.get_optional(SubagentLauncher)
    projects = ctx.deps.caps.get_optional(ProjectStore)
    if launcher is None or projects is None or not ctx.deps.conversation_id:
        return {}
    children = await launcher.worktrees(ctx.deps.owner_id, ctx.deps.conversation_id)
    if not children:
        return {}
    slugs = await projects.slugs(ctx.deps.owner_id)
    return {
        child.handle: {
            "worktree": Place(
                "worktrees", child_worktree_name(slugs.get(child.project_id, ""), child.handle)
            ).path,
            "branch": child.branch,
        }
        for child in children
        if slugs.get(child.project_id)
    }


async def merge_child(ctx: RunContext[RunDeps], name: str) -> dict[str, object]:
    """Land a sub-agent's worktree where this thread works, and retire it."""
    child = await _settled_child(ctx, name)
    worktrees, projects = _worktree_services(ctx)
    project = await projects.get(ctx.deps.owner_id, child.project_id)
    root = Path(project.root_path)
    try:
        if ctx.deps.worktree and ctx.deps.project_id == child.project_id:
            report, into = await _merge_into_worktree(ctx, worktrees, root, child)
        else:
            slug = (await projects.slugs(ctx.deps.owner_id)).get(child.project_id, "")
            report, into = await _apply_to_checkout(ctx, worktrees, root, child, slug)
    except WorktreeBusyError as exc:
        raise refused(
            f"`{child.handle}` cannot be merged while the project's worktree is in use",
            cause=str(exc),
            hints=["its worktree is untouched; carry on with other work and merge it later"],
        ) from exc
    except WorktreeError as exc:
        raise failed(
            f"`{child.handle}` could not be merged",
            cause=str(exc),
            hints=["its worktree is untouched; fix the cause there and merge again"],
        ) from exc
    if not report.merged:
        raise failed(
            f"`{child.handle}`'s changes clash with {into}",
            cause="these files changed on both sides: " + ", ".join(report.conflicts),
            hints=[
                "nothing was changed; edit its worktree to match yours, then merge again",
                "or make the change yourself and agents_discard it",
            ],
        )
    await _record_outcome(ctx, child, "merged")
    ctx.deps.home = None
    return {
        "name": child.handle,
        "into": into,
        "files": report.files,
        "deleted": report.deleted,
    }


async def discard_child(ctx: RunContext[RunDeps], name: str) -> dict[str, object]:
    """Throw a sub-agent's worktree and branch away."""
    child = await _settled_child(ctx, name)
    worktrees, projects = _worktree_services(ctx)
    project = await projects.get(ctx.deps.owner_id, child.project_id)
    await worktrees.discard_child(
        project_id=child.project_id,
        root=Path(project.root_path),
        conversation_id=child.holder_id,
        delegation_id=child.delegation_id,
    )
    await _record_outcome(ctx, child, "discarded")
    ctx.deps.home = None
    return {"name": child.handle, "branch": child.branch}


async def _record_outcome(
    ctx: RunContext[RunDeps], child: ChildWorktree, outcome: BranchState
) -> None:
    """Keep what became of the worktree, which nothing on disk says once it is retired."""
    records = ctx.deps.caps.get_optional(SubagentStore)
    if records is not None:
        await records.settle_worktree(child.conversation_id, outcome)


def _worktree_services(ctx: RunContext[RunDeps]) -> tuple[WorktreeManager, ProjectStore]:
    worktrees = ctx.deps.caps.get_optional(WorktreeManager)
    projects = ctx.deps.caps.get_optional(ProjectStore)
    if worktrees is None or projects is None:
        raise unavailable("worktrees are unavailable in this deployment")
    return worktrees, projects


async def _settled_child(ctx: RunContext[RunDeps], name: str) -> ChildWorktree:
    """The sub-agent's open worktree, once it has stopped writing to it."""
    launcher = require_launcher(ctx)
    conversation_id = ctx.deps.conversation_id or ""
    try:
        child = await launcher.worktree(ctx.deps.owner_id, conversation_id, name)
        view = await launcher.read(ctx.deps.owner_id, conversation_id, name)
    except SubagentUnavailableError as exc:
        raise delegation_failure(exc) from exc
    if view.status == "blocked":
        raise refused(
            f"`{child.handle}` is blocked on a question and may still write to its worktree",
            hints=[
                "answer it with agents_message and merge once it reports done, or "
                + "settle it with agents_stop and merge then"
            ],
        )
    if view.status in {"queued", "running"}:
        raise refused(
            f"`{child.handle}` is still working in its worktree",
            hints=["wait for its report, or stop it with agents_stop first"],
        )
    return child


async def _merge_into_worktree(
    ctx: RunContext[RunDeps], worktrees: WorktreeManager, root: Path, child: ChildWorktree
) -> tuple[MergeReport, str]:
    workspace = await resolve_run_workspace(ctx.deps)
    if workspace is None:
        raise WorktreeError("your worktree could not be opened")
    report = await worktrees.merge_child(
        project_id=child.project_id,
        root=root,
        conversation_id=child.holder_id,
        delegation_id=child.delegation_id,
        into=workspace.root,
    )
    return report, workspace.home_path or str(workspace.root)


async def _apply_to_checkout(
    ctx: RunContext[RunDeps],
    worktrees: WorktreeManager,
    root: Path,
    child: ChildWorktree,
    slug: str,
) -> tuple[MergeReport, str]:
    place = Place("projects", slug)
    home = await resolve_run_home(ctx.deps)
    mount = home.mount(place) if home is not None and slug else None
    if mount is None or not mount.writable:
        raise refused(
            f"{place.path} is read-only to you, so `{child.handle}`'s work cannot land there",
            hints=["its worktree stays open; say in your answer what it holds"],
        )
    changed = await worktrees.child_changes(
        project_id=child.project_id,
        root=root,
        conversation_id=child.holder_id,
        delegation_id=child.delegation_id,
        base_ref=child.base_ref,
    )
    paths = [*changed.files, *changed.deleted]
    log = change_log(ctx.deps)
    await checkpoint(ctx.deps, [mount])
    if log is not None:
        await log.before(mount, paths)
    report = await worktrees.apply_child(
        project_id=child.project_id,
        root=root,
        conversation_id=child.holder_id,
        delegation_id=child.delegation_id,
        base_ref=child.base_ref,
    )
    if log is not None:
        await log.after(mount, paths)
    return report, place.path
