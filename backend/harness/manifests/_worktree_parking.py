"""Leaving a finished sub-agent's worktree committed, for its parent to review and merge.

Private (the underscore keeps manifest discovery from taking it for a feature).
"""

from __future__ import annotations

from pathlib import Path

from core.exceptions import NotFoundError
from core.fork import MergeReport
from harness.manifest import HarnessContext
from models.subagent import SubagentRecord
from services.home.paths import Place
from services.home.table import child_worktree_name
from services.projects import ProjectStore, WorktreeManager
from services.projects.repo import WorktreeError, branch_for, child_branch_for
from services.vm import ConversationMachines
from services.workspace import split_workspace_key

#: How many changed files a parked sub-agent's note names before counting the rest.
_FILES_LISTED = 20


async def park_worktree(ctx: HarnessContext, row: SubagentRecord) -> str | None:
    """Commit a sub-agent's own worktree and say where it is; None if it had none."""
    holder, delegation = split_workspace_key(row.workspace_key or "")
    worktrees = ctx.capabilities.get_optional(WorktreeManager)
    projects = ctx.capabilities.get_optional(ProjectStore)
    if (
        delegation is None
        or delegation != row.delegation_id
        or not row.project_id
        or worktrees is None
        or projects is None
    ):
        return None
    # What it left running writes into the worktree being committed, so its VM goes first.
    machines = ctx.capabilities.get_optional(ConversationMachines)
    if machines is not None and row.workspace_key:
        await machines.release(row.workspace_key)
    try:
        project = await projects.get(row.owner_id, row.project_id)
    except NotFoundError:
        return None
    try:
        changed = await worktrees.child_changes(
            project_id=row.project_id,
            root=Path(project.root_path),
            conversation_id=holder,
            delegation_id=delegation,
            base_ref=row.base_ref or branch_for(holder),
        )
    except WorktreeError:
        return None
    handle = row.handle or row.spec_name
    slug = (await projects.slugs(row.owner_id)).get(row.project_id, "")
    path = Place("worktrees", child_worktree_name(slug, handle)).path
    return _parked_note(handle, path, child_branch_for(holder, delegation), changed)


def _parked_note(handle: str, path: str, branch: str, changed: MergeReport) -> str:
    """Where a sub-agent in a worktree of its own left its work, and what to do with it."""
    files = [*changed.files, *(f"{name} (deleted)" for name in changed.deleted)]
    listed = ", ".join(files[:_FILES_LISTED]) if files else "nothing"
    if len(files) > _FILES_LISTED:
        listed += f", and {len(files) - _FILES_LISTED} more"
    return (
        f"Its work is on branch `{branch}` in {path}, not merged. Changed: {listed}.\n"
        + "  help: review it there with the file tools and fix what needs fixing, then "
        + f"agents_merge `{handle}` to land it where you work, or agents_discard `{handle}` "
        + "to drop it"
    )
