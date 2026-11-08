"""Which places a thread's home holds, on which folders, and which it may write."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from services.projects.repo import common_dir
from services.projects.store import ProjectStore

from .backend import HomeBackend, Mount
from .leases import WriteLeases, place_key
from .paths import MEMORY, SESSION, HomePathError, Place, parse


@dataclass(frozen=True)
class RunHome:
    """One run's home: its mounts, and the place a path naming no group lands in."""

    mounts: tuple[Mount, ...]
    default: Place
    key: str
    backend: HomeBackend = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "backend", HomeBackend(self.mounts, key=self.key, default=self.default)
        )

    def mount(self, place: Place) -> Mount | None:
        return next((m for m in self.mounts if m.place == place), None)

    def place_of(self, path: str) -> Place | None:
        """The mounted place a file tool's path lands in, or None when it names none."""
        located = self.locate(path)
        return located[0].place if located is not None else None

    def locate(self, path: str) -> tuple[Mount, str] | None:
        """The mount a file tool's path lands in and the path inside it, or None."""
        try:
            target = parse(self.backend.spell(path))
        except HomePathError:
            return None
        mount = self.mount(target.place)
        return (mount, target.rel) if mount is not None else None

    def writable(self, place: Place) -> bool:
        mount = self.mount(place)
        return mount is not None and mount.writable

    def with_writable(self, place: Place) -> RunHome:
        mounts = tuple(replace(m, writable=True) if m.place == place else m for m in self.mounts)
        return replace(self, mounts=mounts)


async def thread_mounts(
    *,
    owner_id: str,
    session: Path | None,
    projects: ProjectStore | None,
    memory: Path | None = None,
    memory_writable: bool = True,
    leases: WriteLeases | None,
    lease_holder: str | None,
    filed_project_id: str | None = None,
    filed_writable: bool = False,
    worktree_root: Path | None = None,
    worktree_name: str | None = None,
    child_worktrees: Sequence[tuple[str, str, Path]] = (),
) -> list[Mount]:
    """The thread's session folder, writable, the operator's ``memory`` folder (read-only
    unless ``memory_writable``), then its filed project and any project its
    ``lease_holder`` holds a lease on, the thread's worktree of its filed project at
    ``~/worktrees/<worktree_name>`` (by default its slug), and each worktree of a sub-agent
    it spawned, given as (project id, handle, folder), at ``~/worktrees/<slug>-<handle>``.

    Other registered projects are not mounted, so a thread can't read another project's
    files. A leased project is writable, and the filed project when ``filed_writable`` says
    so: starting a thread in a project is the operator saying the agent works there. A
    worktree is a branch of the thread's own or of its sub-agent's, so it is always writable.
    """
    mounts = [] if session is None else [Mount(SESSION, session, writable=True)]
    if memory is not None:
        mounts.append(Mount(MEMORY, memory, writable=memory_writable))
    if projects is None:
        return mounts
    slugs = await projects.slugs(owner_id)
    roots = await projects.workspace_roots(owner_id)
    held = (
        await leases.held(owner_id, lease_holder)
        if leases is not None and lease_holder
        else set[str]()
    )
    for project_id, slug in sorted(slugs.items(), key=lambda item: item[1]):
        root = roots.get(project_id)
        if root is None or not slug:
            continue
        place = Place("projects", slug)
        filed = project_id == filed_project_id
        leased = place_key(place) in held
        if not filed and not leased:
            continue
        writable = (filed and filed_writable) or leased
        mounts.append(Mount(place, root, writable, project_id=project_id))
        # From the root's side: the worktree's own `.git` file is the agent's to rewrite.
        git_dir = common_dir(root)
        if filed and worktree_root is not None:
            own = Place("worktrees", worktree_name or slug)
            mounts.append(
                Mount(own, worktree_root, writable=True, project_id=project_id, git_dir=git_dir)
            )
        for child_project, handle, folder in child_worktrees:
            if child_project == project_id:
                place = Place("worktrees", child_worktree_name(slug, handle))
                mounts.append(
                    Mount(place, folder, writable=True, project_id=project_id, git_dir=git_dir)
                )
    return mounts


def child_worktree_name(slug: str, handle: str) -> str:
    """The name a sub-agent's worktree has in its parent's home, within the guest's limit."""
    return f"{slug}-{handle}"[:80]


def default_place(
    mounts: Sequence[Mount], filed_slug: str | None, worktree_name: str | None = None
) -> Place | None:
    """Where a path naming no group lands: the thread's worktree, else the project it is
    filed under, else its session folder."""
    places = {m.place for m in mounts}
    if filed_slug:
        own = Place("worktrees", worktree_name or filed_slug)
        for place in (own, Place("projects", filed_slug)):
            if place in places:
                return place
    return SESSION if SESSION in places else None
