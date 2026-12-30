"""The run's home, as a tool and the approval gate see it.

Assembled once per run and memoised on its deps: the thread's session folder, the project it was
started in and any it holds a write lease on, the thread's worktree of its project when it
opened one, and the open worktrees of the sub-agents it spawned.
"""

from __future__ import annotations

import asyncio
import logging
import posixpath
from collections.abc import Iterable
from pathlib import Path

from services.home.backend import Mount
from services.home.changes import ChangeLog, ThreadChanges
from services.home.checkpoints import CheckpointError, Checkpoints, Turn, turn_store
from services.home.leases import WriteLeases
from services.home.paths import (
    AGENTS,
    DRAFTS,
    MEMORY,
    PLUGINS,
    ROUTINES,
    SESSIONS,
    SKILLS,
    HomePathError,
    Place,
    parse,
)
from services.home.scratch import ScratchDirs
from services.home.table import RunHome, default_place, thread_mounts
from services.home.thread_folders import ThreadFolders, leaves_room
from services.library import LibraryFolders
from services.memory import MemoryStore
from services.private_area import PrivateArea
from services.projects.store import ProjectStore
from services.subagents import SubagentLauncher
from services.workspace import sandbox_workspace, split_workspace_key

from .deps import RunDeps
from .workspace import resolve_run_workspace

logger = logging.getLogger(__name__)


async def resolve_run_home(deps: RunDeps) -> RunHome | None:
    """This run's home, or None when it holds no place at all. Read again once the operator
    has changed the thread's folders, by every run sharing its machine, so they agree on what
    it mounts.

    Raises ``WorktreeBusyError`` when the thread's worktree is held elsewhere, which the
    operator has to be told rather than given a home without the project.
    """
    folders = deps.caps.get_optional(ThreadFolders)
    holder = lease_holder(deps)
    revision = folders.revision(holder) if folders is not None and holder else 0
    if deps.home is not None and deps.home_revision == revision:
        return deps.home
    projects = deps.caps.get_optional(ProjectStore)
    scratch_dirs = deps.caps.get_optional(ScratchDirs)
    scratch = (
        sandbox_workspace(scratch_dirs, deps.workspace_key).root
        if scratch_dirs is not None
        else None
    )
    slug = None
    worktree_root: Path | None = None
    worktree_name: str | None = None
    if deps.project_id and projects is not None:
        slug = (await projects.slugs(deps.owner_id)).get(deps.project_id)
        if deps.worktree:
            workspace = await resolve_run_workspace(deps)
            if workspace is not None:
                worktree_root = workspace.root
                if workspace.home_path:
                    worktree_name = posixpath.basename(workspace.home_path)
    held = await thread_mounts(
        owner_id=deps.owner_id,
        session=scratch,
        shared=await _shared_mounts(deps),
        projects=projects,
        leases=deps.caps.get_optional(WriteLeases),
        lease_holder=holder,
        filed_project_id=deps.project_id,
        # A thread on a worktree leaves the operator's working copy alone, and so does a
        # spawned agent whose parent works on one.
        filed_writable=not deps.worktree and not deps.checkout_read_only,
        worktree_root=worktree_root,
        worktree_name=worktree_name,
        child_worktrees=await _child_worktrees(deps),
        # A worktree's machine already boots with every folder share it may have.
        added=(
            await folders.access(deps.owner_id, holder)
            if folders is not None and holder and not deps.worktree
            else None
        ),
    )
    default = default_place(held.mounts, slug, worktree_name)
    if default is None:
        return None
    deps.home_revision = revision
    deps.home = RunHome(
        mounts=tuple(held.mounts),
        default=default,
        key=deps.workspace_key,
        host_only=held.host_only | {SESSIONS},
    )
    return deps.home


async def _shared_mounts(deps: RunDeps) -> list[Mount]:
    """The folders every thread holds: the ordinary sessions' folders, read-only and to the
    file tools only (never the private ones, not even to a private chat: one private chat
    reads another only through `platform_read`, which asks each time); memory and the
    drafts, which a private chat may read but not write, since every chat reads them; and
    the published skills, agents, plugins and routines, read-only, as their stores last
    wrote them out (``services/library.py``)."""
    private = await _is_private(deps)
    writable = not private
    mounts: list[Mount] = []
    scratch = deps.caps.get_optional(ScratchDirs)
    sessions = scratch.sessions_root(private=False) if scratch is not None else None
    if sessions is not None:
        await asyncio.to_thread(sessions.mkdir, parents=True, exist_ok=True)
        mounts.append(Mount(SESSIONS, sessions, writable=False))
    memory = deps.caps.get_optional(MemoryStore)
    if memory is not None:
        mounts.append(Mount(MEMORY, await asyncio.to_thread(memory.folder.ensure), writable))
    folders = deps.caps.get_optional(LibraryFolders)
    if folders is not None:
        published = (
            (SKILLS, folders.skills),
            (AGENTS, folders.agents),
            (PLUGINS, folders.plugins),
            (ROUTINES, folders.routines),
        )
        for place, root in published:
            await asyncio.to_thread(root.mkdir, parents=True, exist_ok=True)
            mounts.append(Mount(place, root, writable=False))
        mounts.append(Mount(DRAFTS, await asyncio.to_thread(folders.ensure_drafts), writable))
    return mounts


async def _is_private(deps: RunDeps) -> bool:
    area = deps.caps.get_optional(PrivateArea)
    if area is None or not deps.conversation_id:
        return False
    return await area.is_private(deps.conversation_id)


async def _child_worktrees(deps: RunDeps) -> list[tuple[str, str, Path]]:
    launcher = deps.caps.get_optional(SubagentLauncher)
    if launcher is None or not deps.conversation_id:
        return []
    children = await launcher.worktrees(deps.owner_id, deps.conversation_id)
    return [(child.project_id, child.handle, child.path) for child in children]


def ledger_thread(deps: RunDeps) -> str | None:
    """The thread whose ledger this run's changes are filed in: the one whose files it works
    in, so a spawned agent's land in its parent's list."""
    owner, _ = split_workspace_key(deps.workspace_key)
    return owner or deps.conversation_id


def ledger_prompt(deps: RunDeps) -> str | None:
    """The prompt this run's changes are filed under in :func:`ledger_thread`: its own turn's
    when it works in its own thread, else the launching turn's."""
    if ledger_thread(deps) == deps.conversation_id:
        return deps.run.prompt_message_id
    return deps.ledger_prompt_message_id


def reads_key(deps: RunDeps) -> str:
    """Whose file reads count for this run: its own thread, a spawned agent's included."""
    return deps.conversation_id or deps.run.id


def change_log(deps: RunDeps) -> ChangeLog | None:
    """Where this run's changes to the operator's project folders are recorded."""
    store = deps.caps.get_optional(ThreadChanges)
    thread = ledger_thread(deps)
    if store is None or not thread:
        return None
    prompt = ledger_prompt(deps)
    return ChangeLog(
        store, owner_id=deps.owner_id, conversation_id=thread, prompt_message_id=prompt
    )


async def checkpoint(deps: RunDeps, mounts: Iterable[Mount]) -> None:
    """Snapshot each of the operator's checkouts, the memory and the drafts among ``mounts``
    before this turn first writes to it, so the turn can be put back
    (``services/home/checkpoints.py``)."""
    store = deps.caps.get_optional(Checkpoints)
    thread = ledger_thread(deps)
    if store is None or not thread:
        return
    turn = Turn(thread, ledger_prompt(deps))
    for mount in mounts:
        key = turn_store(mount)
        if key is None:
            continue
        try:
            await store.begin(deps.run.id, turn, key, mount.root)
        except CheckpointError:
            # The work goes ahead; only putting this turn back is lost.
            logger.warning("checkpoint: could not snapshot %s", mount.root, exc_info=True)


def lease_holder(deps: RunDeps) -> str | None:
    """The conversation whose leases this run works under, or None for none."""
    if deps.leases_from is not None:
        return deps.leases_from or None
    return deps.conversation_id


def may_lease(deps: RunDeps) -> bool:
    """Whether an approval in this run can give its thread a new lease: a spawned agent
    works within what its parent holds."""
    return deps.leases_from is None and not deps.delegated_approved and bool(deps.conversation_id)


async def unmounted_project(deps: RunDeps, home: RunHome, path: str) -> Place | None:
    """The registered project ``path`` names when this run's home does not mount it."""
    try:
        place = parse(home.backend.spell(path)).place
    except HomePathError:
        return None
    if place.kind != "projects" or home.mount(place) is not None:
        return None
    projects = deps.caps.get_optional(ProjectStore)
    if projects is None:
        return None
    slugs = await projects.slugs(deps.owner_id)
    project_id = next((pid for pid, slug in slugs.items() if slug == place.name), None)
    # A folder given to another thread is not this one's to ask for.
    if project_id is None or project_id in await projects.one_off_ids(deps.owner_id):
        return None
    return place


async def fits(deps: RunDeps, home: RunHome, place: Place) -> bool:
    """Whether the thread's machine could also mount the project at ``place``."""
    projects = deps.caps.get_optional(ProjectStore)
    if projects is None:
        return True
    slugs = await projects.slugs(deps.owner_id)
    roots = await projects.workspace_roots(deps.owner_id)
    root = next((roots.get(pid) for pid, slug in slugs.items() if slug == place.name), None)
    return root is None or leaves_room(home.mounts, root)


async def lease(deps: RunDeps, home: RunHome, place: Place) -> RunHome:
    """Let this thread write ``place`` from now on, and the rest of this run at once. A
    project the home did not mount is mounted by rebuilding the home, which raises
    ``WorktreeBusyError`` while another conversation holds the thread's worktree."""
    leases = deps.caps.get_optional(WriteLeases)
    if leases is not None and deps.conversation_id:
        await leases.lease(deps.owner_id, deps.conversation_id, place)
    if home.mount(place) is None:
        deps.home = None
        return await resolve_run_home(deps) or home
    deps.home = home.with_writable(place)
    return deps.home
