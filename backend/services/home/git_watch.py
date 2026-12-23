"""Keeps the agent from leaving a git repository inside a folder it shares with the operator.

A nested `.git` is code the host runs: the operator's editor and their git read its config
and hooks (`core.fsmonitor`, `filter.*`, a `pre-commit` hook) when they touch that folder.
The guest can't write a checkout's own `config`, `hooks/` or `info/` (bound read-only, and
it has no root), but it can create a `.git` anywhere it can write, or a bare repository
git discovers without one. So each writable checkout or worktree a conversation machine
mounts is watched while that machine runs, and a new nested repository is moved out to a
quarantine folder outside every mount, never deleted.
"""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import time
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterable
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from watchfiles import Change, awatch

from core.tasks import STOP_TIMEOUT_S, cancel_and_wait
from services.projects.own_git import OWN_GITS
from services.vm.machines import ConversationMachines
from services.vm.spec import MachineSpec
from services.workspace import DELEGATION_SEP

from .paths import HOME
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
#: The entries git's discovery looks for in a bare repository, lowercased.
_BARE_ENTRIES = frozenset({"head", "objects", "refs", "commondir"})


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
    return name.lower() == ".git"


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


def nested_git(root: Path, changed: Path) -> Path | None:
    """The nested repository a change at ``changed`` falls in, or None: a `.git` in any
    letter case, or a bare repository. ``root`` itself and its own `.git` are not nested."""
    try:
        parts = changed.relative_to(root).parts
    except ValueError:
        return None
    if not parts or is_git_dir_name(parts[0]):
        return None
    for i, part in enumerate(parts):
        if is_git_dir_name(part):
            return root.joinpath(*parts[: i + 1])
        if i > 0 and part.lower() in _BARE_ENTRIES and is_bare_repo(root.joinpath(*parts[:i])):
            return root.joinpath(*parts[:i])
    return None


def watched_change(change: Change, path: str) -> bool:
    """Whether a change could be part of a nested repository; everything else is skipped.
    Every addition counts, because a folder renamed in arrives as one event for its top."""
    return change == Change.added or any(
        is_git_dir_name(part) or part.lower() in _BARE_ENTRIES for part in Path(path).parts
    )


def nested_below(root: Path, added: Path) -> list[Path]:
    """The nested repositories inside a folder that appeared under ``root`` whole, as a
    rename does: built where the watch doesn't look (the checkout's own `.git/objects`),
    then moved in under any name."""
    try:
        parts = added.relative_to(root).parts
    except ValueError:
        return []
    if not parts or is_git_dir_name(parts[0]) or added.is_symlink() or not added.is_dir():
        return []
    found: list[Path] = []
    for current, dirs, files in added.walk():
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
        self._machines: ConversationMachines | None = None

    def attach(self, machines: ConversationMachines) -> None:
        """Follow ``machines``: watch what each one mounts while it runs."""
        self._machines = machines
        machines.on_start(lambda key, spec: self.watch(key, shared_roots(spec), admin_dirs(spec)))
        machines.on_end(self.unwatch)

    def watch(self, key: str, roots: Iterable[Path], admins: Iterable[Path] = ()) -> None:
        """Watch ``roots`` and worktree ``admins`` for ``key``'s machine, replacing what it
        watched before.

        Each one's own `.git` and pointers are recorded as they are now, before the machine
        has run anything, unless a record is still held: another machine watches the
        folder, or the last one ended with a change it never settled, which the watch then
        settles first rather than trusting."""
        resolved = frozenset(root.resolve() for root in roots if root.is_dir())
        admin_set = frozenset(admin.resolve() for admin in admins if admin.is_dir())
        current = self._watches.get(key)
        if (
            current is not None
            and not current.task.done()
            and (current.roots, current.admins) == (resolved, admin_set)
        ):
            return
        self.unwatch(key)
        for root in resolved:
            if OWN_GITS.recorded(root) is None:
                _ = OWN_GITS.record(root)
        for admin in admin_set:
            if admin not in self._pointers:
                self._pointers[admin] = {n: _pointer(admin, n) for n in _ADMIN_POINTERS}
        if not resolved and not admin_set:
            return
        stop = asyncio.Event()
        task = asyncio.create_task(
            self._run(key, resolved, admin_set, stop), name=f"git-watch:{key}"
        )
        self._watches[key] = _Watch(resolved, admin_set, stop, task)

    def unwatch(self, key: str) -> None:
        """Stop ``key``'s watch. A folder no other machine mounts drops its record when it
        is as recorded and the machine is confirmed gone, so the next mount takes the
        operator's own changes in between as the baseline; otherwise the record stays."""
        watch = self._watches.pop(key, None)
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
        watch = self._watches.get(key)
        return watch.roots if watch is not None else frozenset()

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
        before = OWN_GITS.recorded(nested.parent) if is_git_dir_name(nested.name) else None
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
        recorded = OWN_GITS.recorded(nested.parent) if is_git_dir_name(nested.name) else None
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
        self._moved = {at: held for at, held in self._moved.items() if not deleted(at[0])}

    async def stop(self) -> None:
        watches = list(self._watches.values())
        self._watches.clear()
        for watch in watches:
            watch.stop.set()
        for watch in watches:
            await cancel_and_wait(watch.task, STOP_TIMEOUT_S)

    async def _run(
        self, key: str, roots: frozenset[Path], admins: frozenset[Path], stop: asyncio.Event
    ) -> None:
        try:
            # What a previous machine left changed is settled before any new event.
            for admin in admins:
                if not self._pointers_intact(admin):
                    await self._settle_admin(key, admin)
            for root in roots:
                if not OWN_GITS.intact(root):
                    await self._settle_root(key, root)
            async for changes in awatch(
                *roots,
                *admins,
                watch_filter=_watched(admins),
                stop_event=stop,
                debounce=self._debounce_ms,
            ):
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
