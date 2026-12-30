"""Keeps the agent from leaving a git repository inside a folder it shares with the operator.

A nested `.git` is code the host runs: the operator's editor and their git read its config
and hooks (`core.fsmonitor`, `filter.*`, a `pre-commit` hook) when they touch that folder.
The guest can't write a checkout's own `config`, `hooks/` or `info/` (bound read-only, and
it has no root), but it can create a `.git` anywhere it can write, or a bare repository
git discovers without one. So each writable checkout or worktree a conversation machine
mounts is watched while that machine runs, and a new nested repository is moved out to a
quarantine folder outside every mount, never deleted.

A folder the operator added to a thread can hold repositories of their own. Those there when
the machine boots, and any they make later by the write log's account, are locked read-only
inside it and left where they are; each is known by its inode, so one the agent moves along
with its folder is still theirs.
"""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable, Collection, Iterable
from contextlib import aclosing, suppress
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

from anyio import to_thread
from watchfiles import Change
from watchfiles._rust_notify import RustNotify

from core.tasks import STOP_TIMEOUT_S, cancel_and_wait
from services.projects.own_git import OWN_GITS
from services.vm.machines import ConversationMachines
from services.vm.mounts import lock_commands
from services.vm.spec import Bind, MachineSpec
from services.workspace import DELEGATION_SEP

from .paths import HOME, folded
from .within import (
    list_within,
    move_in,
    move_out,
    read_within,
    remove_within,
    stat_within,
    write_file,
)

logger = logging.getLogger(__name__)

#: Long enough to gather a `git init` or a clone's first burst into one batch.
_DEBOUNCE_MS = 300
#: How much of a `.git` file is read to tell a submodule link from anything else.
_GITLINK_MAX_BYTES = 4096
#: The entries git's discovery looks for in a bare repository, by their lowercase.
_BARE_NAMES = {"head": "HEAD", "objects": "objects", "refs": "refs", "commondir": "commondir"}
_BARE_ENTRIES = frozenset(_BARE_NAMES)


@dataclass(frozen=True, slots=True)
class Quarantined:
    """A nested repository moved out of a shared folder."""

    key: str
    #: The watched folder it was found in, on the host.
    root: Path
    #: Its path below ``root``: a `.git`, or a bare repository's folder.
    rel: Path
    #: Where it is now, outside every mount.
    kept_at: Path

    def describe(self, root_path: str) -> str:
        """What the agent is told, with ``root`` named as the agent sees it."""
        # The folder's name is a command's choice; repr keeps a newline in it from forging a line.
        where = repr(f"{root_path}/{self.rel.as_posix()}")
        return (
            f"The git repository created at {where} was moved out "
            "of this shared folder: the operator's own git and editor would run its config "
            "and hooks. The files beside it are untouched. Keep that work out of a nested "
            "repository, or, if the task needs one there, ask the operator with "
            "`project_keep_repository`."
        )


def is_git_dir_name(name: str) -> bool:
    """Whether git would find ``name`` as a `.git`: the operator's Mac matches names
    case-insensitively, so `.GIT` is one too."""
    return folded(name) == ".git"


def is_bare_repo(path: Path) -> bool:
    """What git's discovery accepts as a repository with no `.git` name, read loosely: a
    `HEAD` of any kind (git takes a dangling symlink), and `objects` and `refs` beside it
    or in the folder a `commondir` file names. Run inside one, the operator's git reads its
    `config`."""
    head = path / "HEAD"
    if not (head.is_symlink() or head.exists()):
        return False
    common = path
    link = path / "commondir"
    if link.is_file():
        try:
            target = link.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return True
        common = path / target
    return (common / "objects").exists() and (common / "refs").exists()


def _identity(path: Path) -> tuple[int, int] | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    return info.st_dev, info.st_ino


def _is_own_git(root: Path, name: str) -> bool:
    """Whether ``name`` at ``root`` is the root's own `.git`, which the nested rules leave
    alone. Another spelling is only where the disk opens the same folder for it: elsewhere
    `.GIT` is a folder of its own, and could hide a repository."""
    if name == ".git":
        return True
    here = _identity(root / name) if is_git_dir_name(name) else None
    return here is not None and here == _identity(root / ".git")


def names_bare_part(rel: str) -> bool:
    return any(folded(part) in _BARE_ENTRIES for part in rel.split("/"))


def completes_bare_repo(root: Path, rel: str) -> bool:
    """Whether making ``rel`` under ``root`` would leave a bare repository on its path, read
    as loosely as :func:`is_bare_repo` does."""
    folder = root
    for part in rel.split("/"):
        if folded(part) in _BARE_ENTRIES:
            there = {name for name in _BARE_ENTRIES if os.path.lexists(folder / _BARE_NAMES[name])}
            there.add(folded(part))
            if "head" in there and ("commondir" in there or {"objects", "refs"} <= there):
                return True
        folder = folder / part
    return False


def nested_git(root: Path, changed: Path) -> Path | None:
    """The nested repository a change at ``changed`` falls in, or None: a `.git` in any
    letter case, or a bare repository. ``root`` itself and its own `.git` are not nested."""
    try:
        parts = changed.relative_to(root).parts
    except ValueError:
        return None
    if not parts or _is_own_git(root, parts[0]):
        return None
    for i, part in enumerate(parts):
        if is_git_dir_name(part):
            return root.joinpath(*parts[: i + 1])
        if i > 0 and folded(part) in _BARE_ENTRIES and is_bare_repo(root.joinpath(*parts[:i])):
            return root.joinpath(*parts[:i])
    return None


def watched_change(change: Change, path: str) -> bool:
    """Whether a change could be part of a nested repository; everything else is skipped.
    Every addition counts, because a folder renamed in arrives as one event for its top."""
    return change == Change.added or any(
        is_git_dir_name(part) or folded(part) in _BARE_ENTRIES for part in Path(path).parts
    )


def nested_below(root: Path, added: Path) -> list[Path]:
    """The nested repositories inside a folder that appeared under ``root`` whole, as a
    rename does: built where the watch doesn't look (the checkout's own `.git/objects`),
    then moved in under any name."""
    try:
        parts = added.relative_to(root).parts
    except ValueError:
        return []
    if not parts or _is_own_git(root, parts[0]) or added.is_symlink() or not added.is_dir():
        return []
    return repositories_in(added, root=root)


def repositories_in(folder: Path, *, root: Path | None = None) -> list[Path]:
    """Every repository in ``folder``: each `.git`, and each bare repository but ``root``."""
    found: list[Path] = []
    for current, dirs, files in folder.walk():
        if current != root and is_bare_repo(current):
            found.append(current)
            dirs.clear()
            continue
        found.extend(current / name for name in (*dirs, *files) if is_git_dir_name(name))
        dirs[:] = [name for name in dirs if not is_git_dir_name(name)]
    return found


def _own_git_dir(root: Path) -> Path | None:
    """The repository directory of the checkout or worktree at ``root``: for a worktree,
    the main repository's, which holds `modules/`."""
    try:
        if stat.S_ISDIR(stat_within(root, ".git").st_mode):
            return (root / ".git").resolve()
    except OSError:
        return None
    target = _gitlink_target(root, ".git")
    if target is None:
        return None
    common = read_within(target, "commondir", limit=_GITLINK_MAX_BYTES)
    if common is not None:
        return (target / common[0].decode("utf-8", errors="replace").strip()).resolve()
    return target


def _gitlink_target(root: Path, rel: str) -> Path | None:
    """Where a `gitdir:` link file at ``rel`` points, or None when it isn't one."""
    found = read_within(root, rel, limit=_GITLINK_MAX_BYTES)
    if found is None:
        return None
    head = found[0].decode("utf-8", errors="replace")
    if not head.startswith("gitdir:"):
        return None
    return ((root / rel).parent / head.removeprefix("gitdir:").strip()).resolve()


def is_own_submodule(root: Path, candidate: Path) -> bool:
    """A submodule's link file, pointing into the checkout's own repository, whose files the
    guest can't write."""
    own = _own_git_dir(root)
    rel = candidate.relative_to(root)
    target = _gitlink_target(root, rel.as_posix())
    if own is None or target is None or rel.parent == Path():
        return False
    # The git dir git makes for a submodule at that very folder, and only if it exists:
    # one named but never made is a line of text the agent wrote, and the guest can't
    # make one there. A link copied from another submodule's folder names another dir.
    return target == (own / "modules" / rel.parent).resolve() and target.is_dir()


def shared_roots(spec: MachineSpec) -> list[Path]:
    """The host folders of the projects and worktrees ``spec`` mounts writable."""
    shared = (f"{HOME}/projects/", f"{HOME}/worktrees/")
    return [
        Path(bind.source)
        for bind in spec.binds
        if not bind.read_only and bind.target.startswith(shared)
    ]


def admin_dirs(spec: MachineSpec) -> list[Path]:
    """The worktree admin folders (``<common>/worktrees/<name>``) ``spec`` binds writable at
    their own host path."""
    return [
        Path(bind.source)
        for bind in spec.binds
        if not bind.read_only
        and bind.source == bind.target
        and Path(bind.source).parent.name == "worktrees"
    ]


def _added_binds(spec: MachineSpec) -> list[Bind]:
    """The folders the operator added that the machine may write."""
    return [bind for bind in spec.binds if bind.added and not bind.read_only]


def _safe_key(key: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in key)


#: What git reads from a worktree's admin folder that could point it at config the agent
#: wrote: the shared repository it uses, and the worktree it belongs to.
_ADMIN_POINTERS = ("commondir", "gitdir")
#: Per-worktree config git reads from the admin folder when the repository allows it.
_WORKTREE_CONFIG = "config.worktree"


@dataclass
class _Watch:
    roots: frozenset[Path]
    admins: frozenset[Path]
    stop: asyncio.Event
    task: asyncio.Task[None]
    #: Set once changes are being reported, or the watch has failed.
    ready: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class _Added:
    """The writable folders added to a conversation, as its machine booted with them."""

    #: Where the machine has each.
    targets: dict[Path, str]
    #: The write log's number at boot.
    since: int
    #: The operator's own repositories there, by inode.
    theirs: set[tuple[int, int]] = field(default_factory=set[tuple[int, int]])
    #: Those there at boot that an earlier machine may have put there, which the write log,
    #: starting at boot, can't clear.
    suspect: set[tuple[int, int]] = field(default_factory=set[tuple[int, int]])


def _added_slot(key: str) -> str:
    """The name of the watch over a conversation's added folders."""
    return f"{key}\0added"


#: How long a repository that has just appeared may take to be whole, as a clone's is.
_FINISH_S = 3.0
#: What of a repository holds only data, which git neither runs nor obeys.
_DATA_DIRS = frozenset({"objects", "refs", "logs", "lfs"})


async def _finished(nested: Path) -> bool:
    """Wait until ``nested`` is a link file, or a repository with a ``HEAD`` and a
    ``config``; False when it isn't either in time."""

    def whole() -> bool:
        return nested.is_file() or all((nested / name).is_file() for name in ("HEAD", "config"))

    with suppress(TimeoutError):
        async with asyncio.timeout(_FINISH_S):
            while not await asyncio.to_thread(whole):
                await asyncio.sleep(0.05)
            return True
    return False


def _seen_command(path: str) -> list[str]:
    """Waits in a machine until it sees ``path``: it reads what the host makes a moment late."""
    wait = 'for _ in $(seq 40); do [ -e "$1" ] && exit 0; sleep 0.05; done; exit 1'
    return ["sh", "-c", wait, "sh", path]


def _obeyed_files(nested: Path) -> list[tuple[Path, int]] | None:
    """Every file of ``nested`` that git may run or take settings from, with its inode, or
    None when one is a link of either kind: its content was written somewhere else."""
    if nested.is_symlink():
        return None
    paths = [nested] if nested.is_file() else []
    for current, dirs, files in nested.walk():
        if any((current / name).is_symlink() for name in (*dirs, *files)):
            return None
        dirs[:] = [name for name in dirs if name not in _DATA_DIRS]
        paths.extend(current / name for name in files)
    found: list[tuple[Path, int]] = []
    for path in paths:
        try:
            info = path.lstat()
        except OSError:  # a lock file git has since removed
            continue
        if info.st_nlink > 1:
            return None
        found.append((path, info.st_ino))
    return found


class NestedRepoGuard:
    """Watches each conversation machine's writable shared folders for a new nested `.git`."""

    def __init__(
        self,
        quarantine_dir: Path,
        notify: Callable[[Quarantined], Awaitable[None]] | None = None,
        *,
        debounce_ms: int = _DEBOUNCE_MS,
    ) -> None:
        self._dir: Path = quarantine_dir
        self._notify: Callable[[Quarantined], Awaitable[None]] | None = notify
        self._debounce_ms: int = debounce_ms
        self._watches: dict[str, _Watch] = {}
        self._pending: dict[str, list[Quarantined]] = {}
        #: What each conversation moved out, by where it was, oldest first, so a kept one
        #: goes back.
        self._moved: dict[tuple[str, Path], list[Quarantined]] = {}
        #: Repositories the operator let a conversation keep, left alone from then on.
        self._kept: dict[str, set[Path]] = {}
        #: Each watched admin folder's pointer files as they were at mount.
        self._pointers: dict[Path, dict[str, bytes | None]] = {}
        #: What is known of the folders added to each conversation, since its machine booted.
        self._added: dict[str, _Added] = {}
        self._machines: ConversationMachines | None = None

    def attach(self, machines: ConversationMachines) -> None:
        """Follow ``machines``: watch what each one mounts while it runs."""
        self._machines = machines
        machines.on_start(self._machine_started)
        machines.on_end(self.unwatch)
        machines.guard_with(self)

    def _machine_started(self, key: str, spec: MachineSpec) -> None:
        added = {Path(bind.source) for bind in _added_binds(spec)}
        projects = [root for root in shared_roots(spec) if root not in added]
        self.watch(key, projects, admin_dirs(spec), added=added)

    async def prepare(self, key: str, spec: MachineSpec) -> list[str]:
        """Record the repositories already in the folders added to ``key``, as the operator's,
        and return where the machine has each, for it to lock. One the operator let the
        conversation keep is the agent's to work in."""
        writes = self._machines.writes if self._machines is not None else None
        added = _Added(
            targets={Path(bind.source): bind.target for bind in _added_binds(spec)},
            since=writes.seq() if writes is not None else 0,
        )
        paths: list[str] = []
        for root, target in added.targets.items():
            for found in await asyncio.to_thread(repositories_in, root, root=root):
                identity = _identity(found)
                if identity is None or self.is_kept(key, found):
                    continue
                own = found.parent == root and is_git_dir_name(found.name)
                if own and OWN_GITS.recorded(root) is not None and not OWN_GITS.intact(root):
                    # It changed under a machine whose end was never settled.
                    added.suspect.add(identity)
                    continue
                added.theirs.add(identity)
                # A link can't be locked, but one put in its place has another inode, and
                # the repository it leads to is locked where it is.
                if not found.is_symlink():
                    paths.append(f"{target}/{found.relative_to(root).as_posix()}")
        self._added[key] = added
        return paths

    async def _made_by_operator(self, key: str, root: Path, nested: Path) -> bool:
        """Whether a repository new in an added folder came from the operator's own side, and
        is now locked against the agent: nothing in it that git runs or obeys was written in
        a machine. Anything that can't be told counts as the agent's."""
        machines, added = self._machines, self._added.get(key)
        writes = machines.writes if machines is not None else None
        if machines is None or writes is None or added is None or root not in added.targets:
            return False
        if not await _finished(nested):
            return False
        running, identity = machines.running(key), _identity(nested)
        guest = f"{added.targets[root]}/{nested.relative_to(root).as_posix()}"
        # Locked before it is judged, so the agent can't change it after.
        lock = [_seen_command(guest), *lock_commands([guest])]
        if running and not await machines.as_root(key, lock):
            return False
        found = await asyncio.to_thread(_obeyed_files, nested)
        until = await writes.settle([nested]) if running else writes.seq()
        theirs = found is not None and all(
            writes.wrote(path, added.since, until, inode=inode, replaced=False) is False
            for path, inode in found
        )
        # The path is the agent's to re-point. Moving the folder away and back is in the write
        # log, and anything else left there is another inode. For the same reason a lock is
        # never taken off by path: that could take one off a repository of the operator's.
        return theirs and _identity(nested) == identity and nested.resolve() == nested

    async def ready(self, key: str) -> None:
        """Wait until ``key``'s folders are watched, or a watch has failed."""
        for slot in (key, _added_slot(key)):
            watch = self._watches.get(slot)
            if watch is not None:
                _ = await watch.ready.wait()

    async def settle(self, key: str, spec: MachineSpec) -> None:
        """Move out what the ended machine left in the added folders that the watch had not
        reached, which the next boot would take for the operator's."""
        for bind in _added_binds(spec):
            root = Path(bind.source)
            for found in await asyncio.to_thread(repositories_in, root, root=root):
                _ = await self._quarantine(key, root, found)

    def watch(
        self,
        key: str,
        roots: Iterable[Path],
        admins: Iterable[Path] = (),
        *,
        added: Iterable[Path] = (),
    ) -> None:
        """Watch ``roots``, worktree ``admins`` and the folders ``added`` to the thread for
        ``key``'s machine, replacing what it watched before.

        The added folders have a watcher of their own, started second: one can hold more
        folders than the host may watch, which must not cost the projects their watch."""
        self._start(key, key, roots, admins)
        first = self._watches.get(key)
        self._start(_added_slot(key), key, added, (), after=first.ready if first else None)

    def _start(
        self,
        slot: str,
        key: str,
        roots: Iterable[Path],
        admins: Iterable[Path],
        after: asyncio.Event | None = None,
    ) -> None:
        """Watch for ``key`` under ``slot``, once ``after`` is set.

        Each one's own `.git` and pointers are recorded as they are now, before the machine
        has run anything, unless a record is still held: another machine watches the
        folder, or the last one ended with a change it never settled, which the watch then
        settles first rather than trusting."""
        resolved = frozenset(root.resolve() for root in roots if root.is_dir())
        admin_set = frozenset(admin.resolve() for admin in admins if admin.is_dir())
        current = self._watches.get(slot)
        if (
            current is not None
            and not current.task.done()
            and (current.roots, current.admins) == (resolved, admin_set)
        ):
            return
        self._unwatch(slot, key)
        for root in resolved:
            if OWN_GITS.recorded(root) is None:
                _ = OWN_GITS.record(root)
        for admin in admin_set:
            if admin not in self._pointers:
                self._pointers[admin] = {n: _pointer(admin, n) for n in _ADMIN_POINTERS}
        if not resolved and not admin_set:
            return
        stop, ready = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(
            self._run(key, resolved, admin_set, stop, ready, after), name=f"git-watch:{slot!r}"
        )
        self._watches[slot] = _Watch(resolved, admin_set, stop, task, ready)

    def unwatch(self, key: str) -> None:
        """Stop ``key``'s watch. A folder no other machine mounts drops its record when it
        is as recorded and the machine is confirmed gone, so the next mount takes the
        operator's own changes in between as the baseline; otherwise the record stays."""
        for slot in (key, _added_slot(key)):
            self._unwatch(slot, key)

    def _unwatch(self, slot: str, key: str) -> None:
        watch = self._watches.pop(slot, None)
        if watch is None:
            return
        watch.stop.set()
        if self._machines is not None and self._machines.may_still_run(key):
            return
        still = self._watches.values()
        for root in watch.roots:
            if not any(root in w.roots for w in still) and OWN_GITS.intact(root):
                OWN_GITS.forget(root)
        for admin in watch.admins:
            if not any(admin in w.admins for w in still) and self._pointers_intact(admin):
                _ = self._pointers.pop(admin, None)

    def _pointers_intact(self, admin: Path) -> bool:
        recorded = self._pointers.get(admin, {})
        if os.path.lexists(admin / _WORKTREE_CONFIG):
            return False
        return all(_pointer(admin, name) == was for name, was in recorded.items())

    def watching(self, key: str) -> frozenset[Path]:
        held = (self._watches.get(slot) for slot in (key, _added_slot(key)))
        return frozenset(root for watch in held if watch is not None for root in watch.roots)

    async def keep(self, key: str, nested: Path) -> Quarantined | None:
        """Let ``key``'s conversation keep the repository at ``nested`` (a host path): it is
        left alone from now on, and moved back if it was moved out. Returns what was moved
        back, or None when nothing was waiting in quarantine for that place. Of several
        moved out of one place, the newest goes back first.

        A root's own `.git` is kept in its record, so a restart or another conversation
        leaves it too. Keeping is not trusting: the backend's git still refuses it.

        Raises:
            OSError: It could not be moved back; it stays in quarantine and is not kept.
        """
        kept = self._kept.setdefault(key, set())
        newly_kept = nested not in kept
        # Before the move, so the watch doesn't take out what is being moved back.
        kept.add(nested)
        at_root = _is_own_git(nested.parent, nested.name)
        before = OWN_GITS.recorded(nested.parent) if at_root else None
        own_kept = before is not None and OWN_GITS.keep(nested.parent)
        records = self._moved.get((key, nested), [])
        while records and not records[-1].kept_at.exists():
            _ = records.pop()
        if not records or nested.exists():
            return None
        moved = records.pop()
        try:
            await asyncio.to_thread(move_in, moved.kept_at, moved.root, moved.rel.as_posix())
        except BaseException as exc:
            records.append(moved)
            # A cancelled move carries on in its thread, so only a failed one is un-kept.
            if isinstance(exc, OSError):
                if newly_kept:
                    kept.discard(nested)
                if own_kept and before is not None and before.kind == "none":
                    OWN_GITS.unkeep(nested.parent)
            raise
        return moved

    def is_kept(self, key: str, nested: Path) -> bool:
        at_root = _is_own_git(nested.parent, nested.name)
        recorded = OWN_GITS.recorded(nested.parent) if at_root else None
        if recorded is not None and recorded.kind == "kept":
            return True
        return any(
            nested == kept or nested.is_relative_to(kept) for kept in self._kept.get(key, ())
        )

    def drain(self, key: str) -> list[Quarantined]:
        """What was quarantined for ``key`` since the last drain, for the agent to hear."""
        return self._pending.pop(key, [])

    async def threads_deleted(
        self, _owner_id: str, thread_ids: Collection[str], _private: frozenset[str]
    ) -> None:
        """Drop what is remembered for deleted threads. A machine is keyed by its thread, or
        by its thread and an agent under it."""
        gone = set(thread_ids)

        def deleted(key: str) -> bool:
            return key.partition(DELEGATION_SEP)[0] in gone

        self._pending = {key: held for key, held in self._pending.items() if not deleted(key)}
        self._kept = {key: kept for key, kept in self._kept.items() if not deleted(key)}
        self._added = {key: held for key, held in self._added.items() if not deleted(key)}
        self._moved = {at: held for at, held in self._moved.items() if not deleted(at[0])}

    async def stop(self) -> None:
        watches = list(self._watches.values())
        self._watches.clear()
        for watch in watches:
            watch.stop.set()
        for watch in watches:
            await cancel_and_wait(watch.task, STOP_TIMEOUT_S)

    async def _run(
        self,
        key: str,
        roots: frozenset[Path],
        admins: frozenset[Path],
        stop: asyncio.Event,
        ready: asyncio.Event,
        after: asyncio.Event | None,
    ) -> None:
        try:
            if after is not None:
                _ = await after.wait()
            # What a previous machine left changed is settled before any new event.
            for admin in admins:
                if not self._pointers_intact(admin):
                    await self._settle_admin(key, admin)
            for root in roots:
                if not OWN_GITS.intact(root):
                    await self._settle_root(key, root)
            async with aclosing(
                _changes([*roots, *admins], _watched(admins), self._debounce_ms, stop, ready)
            ) as batches:
                async for changes in batches:
                    for admin in admins:
                        if any(Path(raw).is_relative_to(admin) for _, raw in changes):
                            await self._settle_admin(key, admin)
                    for root in roots:
                        if not OWN_GITS.intact(root):
                            await self._settle_root(key, root)
                    found = {
                        (root, nested)
                        for _, raw in changes
                        for root in roots
                        if (nested := nested_git(root, Path(raw))) is not None
                    }
                    added = _topmost(Path(raw) for change, raw in changes if change == Change.added)
                    for root in roots:
                        for top in added:
                            below = await asyncio.to_thread(nested_below, root, top)
                            found.update((root, nested) for nested in below)
                    for root, nested in sorted(found):
                        _ = await self._quarantine(key, root, nested)
        except asyncio.CancelledError:
            raise
        except Exception:  # a folder gone mid-watch must not take the machine with it
            logger.exception("git watch: stopped watching %s", key)
        finally:
            ready.set()

    async def _settle_root(self, key: str, root: Path) -> None:
        """Puts a worktree's gitlink file back as it was, or moves out a `.git` that
        appeared at a root that had none (or replaced the one it had)."""
        recorded = OWN_GITS.recorded(root)
        if recorded is None or recorded.kind == "kept":
            return
        if recorded.kind == "file" and recorded.text is not None:
            text = recorded.text
            try:
                await asyncio.to_thread(_put_back, root, ".git", text)
            except OSError:
                logger.exception("git watch: could not put back %s/.git", root)
            else:
                logger.warning("git watch: put back the gitlink of %s", root)
            return
        names = await asyncio.to_thread(_git_names, root)
        for name in names:
            _ = await self._quarantine(key, root, root / name, own=True)
        added = self._added.get(key)
        if added is not None and _identity(root / ".git") in added.theirs:
            _ = OWN_GITS.record(root)

    async def _settle_admin(self, key: str, admin: Path) -> None:
        """Puts back a worktree admin folder's pointers and moves out a `config.worktree`."""
        for name, was in self._pointers.get(admin, {}).items():
            if was is not None and _pointer(admin, name) != was:
                try:
                    await asyncio.to_thread(_put_back, admin, name, was)
                except OSError:
                    logger.exception("git watch: could not put back %s/%s", admin, name)
                else:
                    logger.warning("git watch: put back %s/%s", admin, name)
        if os.path.lexists(admin / _WORKTREE_CONFIG):
            _ = await self._quarantine(key, admin, admin / _WORKTREE_CONFIG, own=True)

    async def _quarantine(
        self, key: str, root: Path, nested: Path, *, own: bool = False
    ) -> Quarantined | None:
        """Moves ``nested`` out. ``own`` is the root's own `.git` or an admin file, which no
        submodule rule covers."""
        if not os.path.lexists(nested):
            return None
        if self.is_kept(key, nested) or (not own and is_own_submodule(root, nested)):
            return None
        added = self._added.get(key)
        identity = _identity(nested)
        if added is not None and identity is not None and root in added.targets:
            if identity in added.theirs:
                return None
            if identity not in added.suspect and await self._made_by_operator(key, root, nested):
                added.theirs.add(identity)
                return None
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        rel = nested.relative_to(root)
        kept_at = self._dir / _safe_key(key) / stamp / rel
        try:
            await asyncio.to_thread(
                partial(move_out, restore_on_failure=False), root, rel.as_posix(), kept_at
            )
        except OSError:
            logger.exception("git watch: could not move %s out", nested)
            return None
        moved = Quarantined(key=key, root=root, rel=nested.relative_to(root), kept_at=kept_at)
        logger.warning("git watch: moved nested repository %s to %s", nested, kept_at)
        self._pending.setdefault(key, []).append(moved)
        self._moved.setdefault((key, nested), []).append(moved)
        if self._notify is not None:
            try:
                await self._notify(moved)
            except Exception:  # the move stands whether or not the operator heard of it
                logger.exception("git watch: could not notify about %s", nested)
        return moved


#: How often the watching thread looks for a change or a stop, and for how long at a time.
_STEP_MS = 50
_WAIT_MS = 5_000


async def _changes(
    paths: list[Path],
    accept: Callable[[Change, str], bool],
    debounce_ms: int,
    stop: asyncio.Event,
    ready: asyncio.Event,
) -> AsyncGenerator[set[tuple[Change, str]]]:
    """Batches of accepted changes below ``paths`` until ``stop``, ``ready`` being set once
    they are watched. ``watchfiles.awatch`` starts its watcher on the event loop, which
    stalls the app for seconds on a large folder."""
    names = [str(path) for path in paths]
    # Unreadable folders are skipped: the agent, who is the same user, can't write there.
    watcher = await asyncio.to_thread(RustNotify, names, False, False, 0, True, True)
    ready.set()
    try:
        while not stop.is_set():
            batch = await to_thread.run_sync(
                watcher.watch, debounce_ms, _STEP_MS, _WAIT_MS, stop, abandon_on_cancel=False
            )
            if isinstance(batch, str):
                continue
            changes = {(Change(kind), path) for kind, path in batch}
            accepted = {(kind, path) for kind, path in changes if accept(kind, path)}
            if accepted:
                yield accepted
    finally:
        stop.set()
        await asyncio.to_thread(watcher.close)


def _topmost(paths: Iterable[Path]) -> list[Path]:
    """``paths`` without any that sits inside another, so a clone's burst is walked once."""
    kept: list[Path] = []
    for path in sorted(set(paths)):
        if not kept or not path.is_relative_to(kept[-1]):
            kept.append(path)
    return kept


def _watched(admins: frozenset[Path]) -> Callable[[Change, str], bool]:
    """Every change in an admin folder counts; elsewhere, :func:`watched_change`."""

    def accept(change: Change, path: str) -> bool:
        return any(Path(path).is_relative_to(a) for a in admins) or watched_change(change, path)

    return accept


def _pointer(admin: Path, name: str) -> bytes | None:
    found = read_within(admin, name, limit=_GITLINK_MAX_BYTES)
    return found[0] if found is not None else None


def _put_back(root: Path, rel: str, text: bytes) -> None:
    """``text`` at ``rel`` as a plain file, in place of whatever is there now."""
    with suppress(FileNotFoundError):
        if not stat.S_ISREG(stat_within(root, rel).st_mode):
            remove_within(root, rel)
    write_file(root, rel, text)


def _git_names(root: Path) -> list[str]:
    """The names at ``root`` git would take for its `.git`, in any letter case."""
    try:
        return [entry.name for entry in list_within(root, "") if is_git_dir_name(entry.name)]
    except OSError:
        return []
