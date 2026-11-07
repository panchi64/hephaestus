"""The `project` category — what the agent is working in.

Two read-only tools answer questions the model would otherwise guess at: *what projects
exist* and *which one is this conversation in*. ``open_worktree`` is the agent's own call
to open a worktree of its project, a branch of its own beside the operator's folder.
``keep_repository`` and ``set_hook`` are exits: each asks the operator for something the
VM can't do in their repository, keeping a nested repository the watch would move out,
and installing a hook their git will run. Creating or binding a project is the operator's
act, so there is no tool for it.

The active project comes from ``ctx.deps.project_id``, which the chat layer resolves from
the **conversation's** binding rather than the live request: a run must keep reporting the
project it started in even if the operator switches away mid-turn.
"""

from __future__ import annotations

from pydantic_ai import FunctionToolset, RunContext

from services.home.git_watch import NestedRepoGuard
from services.home.paths import Place, parse
from services.projects import ProjectStore
from services.projects.hooks import HookError, write_hook
from services.projects.worktree import WorktreeBusyError
from services.worktree_switch import WorktreeSwitch
from tools.deps import RunDeps
from tools.home import resolve_run_home
from tools.workspace import resolve_run_workspace, run_workspace, unavailable

_UNAVAILABLE = "Projects are unavailable in this deployment."


def project_toolset() -> FunctionToolset[RunDeps]:
    toolset = FunctionToolset[RunDeps]()

    # Named explicitly rather than by the function name: the namespaced tool the model
    # sees is `project_list`, and shadowing the `list` builtin to get there would be a
    # poor trade for a name the decorator can simply be told.
    @toolset.tool(name="list")
    async def list_projects(ctx: RunContext[RunDeps]) -> dict[str, object]:
        """Returns the operator's projects, the folders they work in: each one's `id`,
        `name`, its `path` in your home, whether it is `mounted` in your home now, whether
        it is a git repository, and whether it has uncommitted changes. `active_project_id`
        says which one this conversation is filed under, if any. An unmounted project can't
        be read; writing a file to its path asks the operator to mount it.

        Use it when the operator names a project you have not seen in this conversation,
        so you work on the path it lives at rather than a guess.
        """
        store = ctx.deps.caps.get_optional(ProjectStore)
        if store is None:
            return {"available": False, "detail": _UNAVAILABLE}
        views = await store.list(ctx.deps.owner_id)
        slugs = await store.slugs(ctx.deps.owner_id)
        try:
            home = await resolve_run_home(ctx.deps)
        except WorktreeBusyError:
            home = None
        return {
            "available": True,
            "active_project_id": ctx.deps.project_id,
            "projects": [
                {
                    "id": v.id,
                    "name": v.name,
                    "path": Place("projects", slugs.get(v.id, "")).path,
                    "mounted": home is not None
                    and home.mount(Place("projects", slugs.get(v.id, ""))) is not None,
                    "is_git_repo": v.probe.is_git_repo,
                    "uncommitted_changes": v.probe.uncommitted_changes,
                }
                for v in views
            ],
        }

    @toolset.tool(name="active")
    async def active_project(ctx: RunContext[RunDeps]) -> dict[str, object]:
        """Returns the project this conversation is filed under, if any: its `name`,
        `path`, `base_ref`, whether it has uncommitted changes, and, when this
        conversation works in a worktree, the `worktree_path` your file and shell tools
        act on.

        In a worktree, the operator's uncommitted changes are not visible to you, because
        the worktree branches from the project's base ref. What you report from there
        reflects that ref, so when their folder has uncommitted changes, say which you saw.
        """
        store = ctx.deps.caps.get_optional(ProjectStore)
        if store is None:
            return {"available": False, "detail": _UNAVAILABLE}
        if ctx.deps.project_id is None:
            return {"available": True, "project": None, "worktree": False}
        view = await store.get(ctx.deps.owner_id, ctx.deps.project_id)
        slug = (await store.slugs(ctx.deps.owner_id)).get(view.id, "")
        worktree_path = Place("worktrees", slug).path
        if ctx.deps.worktree:
            try:
                workspace = await resolve_run_workspace(ctx.deps)
            except WorktreeBusyError:
                workspace = None
            if workspace is not None and workspace.home_path is not None:
                worktree_path = workspace.home_path
        return {
            "available": True,
            "worktree": ctx.deps.worktree,
            "project": {
                "id": view.id,
                "name": view.name,
                "path": Place("projects", slug).path,
                **({"worktree_path": worktree_path} if ctx.deps.worktree else {}),
                "base_ref": view.base_ref,
                "is_git_repo": view.probe.is_git_repo,
                "uncommitted_changes": view.probe.uncommitted_changes,
            },
        }

    @toolset.tool(name="open_worktree")
    async def open_worktree(ctx: RunContext[RunDeps]) -> str:
        """Opens a git worktree of this conversation's project: a separate checkout on a
        branch of its own at `~/worktrees/<name>`, whose changes reach the operator's
        folder only when they merge the branch.

        Use it before work that should stay apart from their working copy: a risky or
        sprawling change, or one that would collide with what they are doing. Small edits
        belong in their folder. Open it before you start editing, because the worktree
        branches from the project's base ref and uncommitted changes in their folder,
        including edits you already made there, do not come with you.

        From your next step on, relative paths in the file and shell tools land in the
        worktree, and the operator's folder is read-only to you. `cd` into the worktree
        to run commands there. Returns the branch and where the worktree is.
        """
        deps = ctx.deps
        if deps.worktree:
            return "This conversation already works in a worktree."
        if deps.project_id is None or deps.conversation_id is None:
            return "This conversation is not filed under a project, so there is nothing to open."
        if deps.workspace_key != deps.conversation_id:
            return "A delegated agent works in its parent's workspace and cannot move it."
        switch = deps.caps.get_optional(WorktreeSwitch)
        if switch is None or not await switch.open(deps.conversation_id):
            return "Worktrees are unavailable in this deployment."
        deps.worktree = True
        deps.workspace = None
        deps.home = None
        try:
            workspace = await run_workspace(ctx)
        except WorktreeBusyError as exc:
            return f"Recorded the worktree, but it is busy: {exc}"
        if workspace is None:
            return unavailable(deps)
        where = workspace.display("").rstrip("/")
        return (
            f"Opened a worktree on branch `{workspace.branch}` at {where}. Relative paths in "
            "the shell and file tools land there from your next step; `cd` there to run "
            "commands in it."
        )

    @toolset.tool(name="keep_repository", requires_approval=True)
    async def keep_repository(ctx: RunContext[RunDeps], path: str, reason: str) -> str:
        """Asks the operator to let a git repository stay inside a project folder. A
        repository made there (`git init`, a clone, a bare one) is moved out, because the
        operator's own git and editor would run its config and hooks. Call this when the
        task needs one in place, such as a vendored clone the build expects. Once
        approved it is moved back if it was moved out, and left alone for the rest of this
        conversation.

        Args:
            path: The repository, or the folder holding its `.git`
                (`~/projects/<name>/vendor/lib`).
            reason: Why the work needs a repository at that place.
        """
        del reason  # The approval card reads it from the call's arguments.
        guard = ctx.deps.caps.get_optional(NestedRepoGuard)
        home = await resolve_run_home(ctx.deps)
        located = home.locate(path) if home is not None else None
        if guard is None or located is None or located[0].project_id is None:
            return f"{path} is not inside one of this conversation's project folders."
        mount, rel = located
        nested = mount.root / rel
        restored = [
            moved
            for candidate in (nested, nested / ".git")
            if (moved := await guard.keep(ctx.deps.workspace_key, candidate)) is not None
        ]
        if restored:
            return f"Moved the repository back to {path}; it stays for this conversation."
        return f"A repository at {path} is left alone for the rest of this conversation."

    @toolset.tool(name="set_hook", requires_approval=True)
    async def set_hook(ctx: RunContext[RunDeps], hook: str, script: str, reason: str) -> str:
        """Asks the operator to install a git hook in this conversation's project, which
        your computer can't write: hooks run on the operator's machine whenever their git
        runs one. The card shows them the script, which runs on their machine rather than
        your VM. Replaces a hook of the same name.

        Args:
            hook: The hook's name, e.g. `pre-commit` or `commit-msg`.
            script: The whole script, starting with a `#!` line.
            reason: What the hook does for the project and why it should exist.
        """
        del reason  # The approval card reads it from the call's arguments.
        home = await resolve_run_home(ctx.deps)
        mount = home.mount(parse(home.default.path).place) if home is not None else None
        if mount is None or mount.project_id is None:
            return "This conversation works in no project, so there is nowhere to put a hook."
        git_dir = mount.git_dir or mount.root / ".git"
        try:
            target = write_hook(git_dir, hook, script)
        except (HookError, OSError) as exc:
            return f"The hook was not installed: {exc}"
        return f"Installed the {hook} hook at {target}."

    return toolset
