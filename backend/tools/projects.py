"""The `project` category — what the agent is working in.

``open_worktree`` is the agent's own call to open a worktree of its project, a branch of
its own beside the operator's folder. ``commit`` commits in the operator's checkout through
the backend's git, since the VM binds its `.git` read-only (``services/projects/commit.py``).
``keep_repository`` and ``set_hook`` are exits: each
asks the operator for something the VM can't do in their repository, keeping a nested
repository the watch would move out, and installing a hook their git will run. Creating or
binding a project is the operator's act, so there is no tool for it.

Which projects exist and which one this conversation is in ride the tail of every turn
(:func:`projects_context`). The active project comes from the **conversation's** binding
rather than the live request: a run must keep reporting the project it started in even if
the operator switches away mid-turn.
"""

from __future__ import annotations

from pathlib import Path

from pydantic_ai import FunctionToolset, ModelRetry, RunContext, ToolFailed

from core.diagnostics import render_tool_error
from services.home.git_watch import NestedRepoGuard
from services.home.paths import Place, parse
from services.home.thread_folders import ThreadFolders
from services.projects import ProjectStore
from services.projects.commit import commit_checkout
from services.projects.hooks import HookError, write_hook
from services.projects.repo import WorktreeError, agent_made_repository
from services.projects.worktree import WorktreeBusyError
from services.workspace import split_workspace_key
from services.worktree_switch import WorktreeSwitch
from tools.deps import PromptContextRequest, RunDeps
from tools.failures import failed, refused, unavailable
from tools.home import checkpoint, resolve_run_home
from tools.workspace import no_workspace, run_workspace

_PREAMBLE = (
    "The operator's projects, the folders they work in. A project not mounted in your home "
    "can't be read; writing a file at its path asks the operator to mount it."
)

_FOLDERS_PREAMBLE = (
    "Folders the operator added to this conversation. They are the real files on the "
    "operator's computer, and changes there can't be put back: move or rename freely when the "
    "task calls for it, but delete or overwrite a file only when they asked for that."
)


async def projects_context(req: PromptContextRequest) -> str:
    """The operator's projects, the one this conversation works in and the folders added to
    it, for the tail of this turn's prompt."""
    store = req.caps.get_optional(ProjectStore)
    if store is None:
        return ""
    blocks = (await _projects_block(req, store), await _folders_block(req))
    return "\n\n".join(block for block in blocks if block)


async def _folders_block(req: PromptContextRequest) -> str:
    """The folders the operator added to the thread this run's files belong to."""
    folders = req.caps.get_optional(ThreadFolders)
    thread = split_workspace_key(req.workspace_key)[0] or req.conversation_id
    if folders is None or not thread or req.worktree:
        return ""
    views = await folders.list(req.owner_id, thread)
    if not views:
        return ""
    lines = [
        f"- {Place('projects', view.slug).path} — {view.root.name!r}, "
        + ("you may change it" if view.writable else "read only")
        for view in views
    ]
    return "\n".join([_FOLDERS_PREAMBLE, "", *lines])


async def _projects_block(req: PromptContextRequest, store: ProjectStore) -> str:
    views = await store.list(req.owner_id)
    if not views:
        return ""
    lines = [_PREAMBLE, ""]
    for view in views:
        facts = [Place("projects", view.slug).path]
        facts.append("git" if view.probe.is_git_repo else "not a git repository")
        if view.probe.uncommitted_changes:
            facts.append("uncommitted changes")
        if view.id == req.project_id:
            facts.append(f"base ref {view.base_ref}")
            if req.worktree:
                facts.append(f"you work in its worktree at {Place('worktrees', view.slug).path}")
            lines.append(f"- {view.name} ({', '.join(facts)}) — this conversation's project")
        else:
            lines.append(f"- {view.name} ({', '.join(facts)})")
    if req.worktree and req.project_id is not None:
        lines += [
            "",
            "A worktree branches from the project's base ref, so the operator's uncommitted "
            + "changes are not in it; when their folder has some, say which you saw.",
        ]
    return "\n".join(lines)


def project_toolset() -> FunctionToolset[RunDeps]:
    toolset = FunctionToolset[RunDeps]()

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
            raise unavailable(
                "this conversation is not filed under a project, so there is nothing to open"
            )
        if deps.workspace_key != deps.conversation_id:
            raise refused("a delegated agent works in its parent's workspace and cannot move it")
        folders = deps.caps.get_optional(ThreadFolders)
        if folders is not None and await folders.access(deps.owner_id, deps.conversation_id):
            raise refused(
                "the operator added folders to this conversation, and a worktree leaves no "
                "room to mount them",
                hints=["work in the project's folder, or ask them to remove the added folders"],
            )
        switch = deps.caps.get_optional(WorktreeSwitch)
        if switch is None or not await switch.open(deps.conversation_id):
            raise unavailable("worktrees are unavailable in this deployment")
        deps.worktree = True
        deps.workspace = None
        deps.home = None
        try:
            workspace = await run_workspace(ctx)
        except WorktreeBusyError as exc:
            raise failed("the worktree is recorded, but it is busy", cause=str(exc)) from exc
        if workspace is None:
            raise no_workspace(deps)
        where = workspace.display("").rstrip("/")
        return (
            f"Opened a worktree on branch `{workspace.branch}` at {where}. Relative paths in "
            "the shell and file tools land there from your next step; `cd` there to run "
            "commands in it."
        )

    @toolset.tool(name="commit")
    async def commit(
        ctx: RunContext[RunDeps],
        message: str,
        paths: list[str] | None = None,
        branch: str | None = None,
    ) -> str:
        """Commits changes in this conversation's project folder, the operator's own
        checkout, whose `.git` your computer's git reads but can't write. Commit there when
        the operator asks you to; their commits are otherwise theirs to make. In a
        worktree, or in a repository you made in the folder yourself, `git commit` in the
        shell does it.

        Stages `paths`, or every change in the folder when none are given, so name the
        files when the operator has changes of their own. The commit is theirs, under
        their git identity: a past-tense subject that names the change, and a body for
        the reasons it can't carry.

        Args:
            message: The commit message, subject line first.
            paths: Files or folders to stage, as paths in the project.
            branch: Switch to this branch first, creating it from the current commit when
                it doesn't exist; uncommitted changes come along.
        """
        home = await resolve_run_home(ctx.deps)
        mount = home.mount(home.default) if home is not None else None
        if mount is None or mount.project_id is None or mount.place.kind != "projects":
            if ctx.deps.worktree:
                raise refused(
                    "you work in a worktree, so this tool does not commit there",
                    hints=["commit with `git` in the shell"],
                )
            raise unavailable(
                "this conversation works in no project folder, so there is nothing to commit"
            )
        if not mount.writable:
            raise refused(f"{mount.place.path} is read-only to you, so you cannot commit there")
        rels: list[str] = []
        for path in paths or []:
            located = home.locate(path) if home is not None else None
            if located is None or located[0] is not mount:
                raise ModelRetry(
                    render_tool_error(
                        f"{path} is not in {mount.place.path}",
                        hints=["pass paths inside the project folder"],
                    )
                )
            rels.append(located[1] or ".")
        if agent_made_repository(mount.root):
            raise _made_here(ctx.deps, mount.root, mount.place.path)
        await checkpoint(ctx.deps, [mount])
        try:
            done = await commit_checkout(mount.root, message, paths=rels, branch=branch)
        except WorktreeError as exc:
            raise failed("nothing was committed", cause=str(exc)) from exc
        if done is None:
            return "Nothing was committed: there are no changes to stage."
        return f"Committed on `{done.branch}`:\n{done.stat}"

    @toolset.tool(name="keep_repository", requires_approval=True)
    async def keep_repository(ctx: RunContext[RunDeps], path: str, reason: str) -> str:
        """Asks the operator to let a git repository stay inside a project folder. A
        repository made there (`git init`, a clone, a bare one) is moved out, because the
        operator's own git and editor would run its config and hooks. Call this when the
        task needs one in place, such as a vendored clone the build expects. Once
        approved it is moved back if it was moved out, and left alone for the rest of this
        conversation. Commit in it with `git` in the shell.

        Args:
            path: The repository, or the folder holding its `.git`
                (`~/projects/<name>/vendor/lib`).
            reason: Why the work needs a repository at that place.
        """
        del reason  # The approval card reads it from the call's arguments.
        guard = ctx.deps.caps.get_optional(NestedRepoGuard)
        if guard is None:
            raise unavailable(
                "this deployment does not move repositories out of project folders",
                hints=["there is nothing to keep; a repository there stays where it is"],
            )
        home = await resolve_run_home(ctx.deps)
        located = home.locate(path) if home is not None else None
        if located is None or located[0].project_id is None:
            raise ModelRetry(
                render_tool_error(
                    f"{path} is not inside one of this conversation's project folders",
                    hints=["pass a path under `~/projects/<name>`"],
                )
            )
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
            raise unavailable(
                "this conversation works in no project, so there is nowhere to put a hook"
            )
        git_dir = mount.git_dir or mount.root / ".git"
        try:
            target = write_hook(git_dir, hook, script)
        except (HookError, OSError) as exc:
            raise failed("the hook was not installed", cause=str(exc)) from exc
        return f"Installed the {hook} hook at {target}."

    return toolset


def _made_here(deps: RunDeps, root: Path, where: str) -> ToolFailed:
    """The refusal for a project whose `.git` the agent made: the backend's git would run
    the filters its config names, so that repository is committed from the shell."""
    guard = deps.caps.get_optional(NestedRepoGuard)
    kept = guard is None or guard.is_kept(deps.workspace_key, root / ".git")
    cause = (
        f"the git repository at {where} was made inside your computer, and this tool's git "
        + "never runs on one made there"
    )
    if kept:
        return refused(
            "nothing was committed",
            cause=cause,
            hints=[f"commit with `git` in the shell, in {where}"],
        )
    return refused(
        "nothing was committed",
        cause=cause + "; until the operator keeps it, it is moved out of the project",
        hints=[f"call `project_keep_repository` for {where}, then commit with `git` in the shell"],
    )
