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
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from watchfiles import Change, awatch

from core.tasks import STOP_TIMEOUT_S, cancel_and_wait
from services.vm.machines import ConversationMachines, MachineSpec

from .paths import HOME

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
        return (
            f"The git repository created at {root_path}/{self.rel.as_posix()} was moved out "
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
    dot_git = root / ".git"
    if dot_git.is_dir():
        return dot_git.resolve()
    target = _gitlink_target(dot_git)
    if target is None:
        return None
    common = target / "commondir"
    if common.is_file():
        return (target / common.read_text(encoding="utf-8").strip()).resolve()
    return target


def _gitlink_target(path: Path) -> Path | None:
    """Where a `gitdir:` link file points, or None when ``path`` isn't one."""
    if path.is_symlink() or not path.is_file():
        return None
    with path.open("rb") as handle:
        head = handle.read(_GITLINK_MAX_BYTES).decode("utf-8", errors="replace")
    if not head.startswith("gitdir:"):
        return None
    return (path.parent / head.removeprefix("gitdir:").strip()).resolve()


def is_own_submodule(root: Path, candidate: Path) -> bool:
    """A submodule's link file, pointing into the checkout's own repository, whose files the
    guest can't write."""
    own = _own_git_dir(root)
    target = _gitlink_target(candidate)
    return own is not None and target is not None and target.is_relative_to(own / "modules")


def shared_roots(spec: MachineSpec) -> list[Path]:
    """The host folders of the projects and worktrees ``spec`` mounts writable."""
    shared = (f"{HOME}/projects/", f"{HOME}/worktrees/")
    return [
        Path(bind.source)
        for bind in spec.binds
        if not bind.read_only and bind.target.startswith(shared)
    ]


def _safe_key(key: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in key)


@dataclass
class _Watch:
    roots: frozenset[Path]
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
        #: What each conversation moved out, by where it was, so a kept one goes back.
        self._moved: dict[tuple[str, Path], Quarantined] = {}
        #: Repositories the operator let a conversation keep, left alone from then on.
        self._kept: dict[str, set[Path]] = {}

    def attach(self, machines: ConversationMachines) -> None:
        """Follow ``machines``: watch what each one mounts while it runs."""
        machines.on_start(lambda key, spec: self.watch(key, shared_roots(spec)))
        machines.on_end(self.unwatch)

    def watch(self, key: str, roots: Iterable[Path]) -> None:
        """Watch ``roots`` for ``key``'s machine, replacing what it watched before."""
        resolved = frozenset(root.resolve() for root in roots if root.is_dir())
        current = self._watches.get(key)
        if current is not None and current.roots == resolved:
            return
        self.unwatch(key)
        if not resolved:
            return
        stop = asyncio.Event()
        task = asyncio.create_task(self._run(key, resolved, stop), name=f"git-watch:{key}")
        self._watches[key] = _Watch(resolved, stop, task)

    def unwatch(self, key: str) -> None:
        watch = self._watches.pop(key, None)
        if watch is not None:
            watch.stop.set()

    def watching(self, key: str) -> frozenset[Path]:
        watch = self._watches.get(key)
        return watch.roots if watch is not None else frozenset()

    async def keep(self, key: str, nested: Path) -> Quarantined | None:
        """Let ``key``'s conversation keep the repository at ``nested`` (a host path): it is
        left alone from now on, and moved back if it was moved out. Returns what was moved
        back, or None when nothing was waiting in quarantine for that place."""
        self._kept.setdefault(key, set()).add(nested)
        moved = self._moved.pop((key, nested), None)
        if moved is None or not moved.kept_at.exists() or nested.exists():
            return None
        await asyncio.to_thread(_move, moved.kept_at, nested)
        return moved

    def _is_kept(self, key: str, nested: Path) -> bool:
        return any(
            nested == kept or nested.is_relative_to(kept) for kept in self._kept.get(key, ())
        )

    def drain(self, key: str) -> list[Quarantined]:
        """What was quarantined for ``key`` since the last drain, for the agent to hear."""
        return self._pending.pop(key, [])

    async def stop(self) -> None:
        watches = list(self._watches.values())
        self._watches.clear()
        for watch in watches:
            watch.stop.set()
        for watch in watches:
            await cancel_and_wait(watch.task, STOP_TIMEOUT_S)

    async def _run(self, key: str, roots: frozenset[Path], stop: asyncio.Event) -> None:
        try:
            async for changes in awatch(
                *roots, watch_filter=watched_change, stop_event=stop, debounce=self._debounce_ms
            ):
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

    async def _quarantine(self, key: str, root: Path, nested: Path) -> Quarantined | None:
        if not nested.exists() and not nested.is_symlink():
            return None
        if is_own_submodule(root, nested) or self._is_kept(key, nested):
            return None
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        kept_at = self._dir / _safe_key(key) / stamp / nested.relative_to(root)
        try:
            await asyncio.to_thread(_move, nested, kept_at)
        except OSError:
            logger.exception("git watch: could not move %s out", nested)
            return None
        moved = Quarantined(key=key, root=root, rel=nested.relative_to(root), kept_at=kept_at)
        logger.warning("git watch: moved nested repository %s to %s", nested, kept_at)
        self._pending.setdefault(key, []).append(moved)
        self._moved[(key, nested)] = moved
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


def _move(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = shutil.move(source, target)
