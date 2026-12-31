"""Per-turn snapshots of the operator's project folders, memory and drafts, so a turn can be
put back whatever wrote to them: a file tool, a VM command, a formatter it started.

Each project has a bare git store under the encrypted volume, outside every mount, run with
no system or global config and the hook, fsmonitor, pager and signing pins: nothing in the
operator's repository configures it, and nothing is written into their `.git`. A turn's
first write takes a ``before`` snapshot; each run that ends in the turn moves its ``after``.
Ignored files are included, except regenerable folders and files over the size cap, which
are listed in the snapshot so putting back never deletes one it didn't keep. A folder holding
its own `.git` (a submodule, a nested clone) is left to that repository.

Putting a turn back restores each path the turn changed, where the path still holds what
the turn left; one changed since is reported rather than overwritten.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import stat
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from core.keyed_locks import KeyedLocks
from services.sandbox.gitenv import COMMIT_EMAIL, COMMIT_NAME, GIT_ARG_PINS

from .backend import Mount
from .changes import MAX_KEPT_BYTES, ChangeLog, RevertReport
from .git_watch import is_own_submodule
from .paths import DRAFTS, MEMORY, Place
from .within import (
    LinkRefused,
    link_text,
    make_link,
    parts_of,
    read_file,
    remove_empty_dirs,
    remove_within,
    stat_within,
    write_file,
)

#: The store each shared folder's history is kept in, beside the projects' (keyed by id).
SHARED_STORES: dict[Place, str] = {MEMORY: "home-memory", DRAFTS: "home-drafts"}


def turn_store(mount: Mount) -> str | None:
    """The store a turn's writes to ``mount`` are snapshotted in, or None when they aren't."""
    if mount.added:
        return None
    if mount.place in SHARED_STORES:
        return SHARED_STORES[mount.place] if mount.writable else None
    return mount.project_id if ChangeLog.records(mount) else None


#: Folders a package manager or build rebuilds, never snapshotted at any depth.
REGENERABLE = frozenset(
    {
        "node_modules",
        ".venv",
        ".venv-vm",
        "venv",
        "target",
        "dist",
        "build",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".next",
        ".turbo",
        ".cache",
    }
)

#: A repository's own store, and the harness shell's state (its working directory and
#: background logs, which ignore themselves).
_NOT_SNAPSHOTTED = frozenset({".git", ".pydantic-ai-harness"})

type Which = Literal["before", "after"]
type ChangeStatus = Literal["added", "modified", "deleted"]

_OVERSIZE_HEADER = "oversize:"
_SYMLINK_MODE = "120000"
_REF_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")
_STATUS: dict[str, ChangeStatus] = {"A": "added", "M": "modified", "D": "deleted", "T": "modified"}


class CheckpointError(Exception):
    """A git call in the checkpoint store failed, with git's message."""


@dataclass(frozen=True, slots=True)
class Turn:
    """The turn a snapshot belongs to; sub-agent runs file under their launching turn."""

    conversation_id: str
    prompt_id: str | None

    def ref(self, which: Which) -> str:
        conv = _REF_UNSAFE.sub("_", self.conversation_id)
        prompt = _REF_UNSAFE.sub("_", self.prompt_id or "none")
        return f"refs/turns/{conv}/{prompt}/{which}"


@dataclass(frozen=True, slots=True)
class TurnChange:
    path: str
    status: ChangeStatus


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A folder as a tree in a store, and the inode each of its paths named then."""

    tree: str
    inodes: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class FileChange:
    """One file a command changed, with its bytes before and after; None for a side where
    it didn't exist or is a symlink."""

    path: str
    status: ChangeStatus
    before: bytes | None
    after: bytes | None


@dataclass(frozen=True, slots=True)
class _Entry:
    mode: str
    blob: str | None


@dataclass(frozen=True, slots=True)
class _Begun:
    turn: Turn
    project_id: str
    root: Path


#: The store key prefix of a place in the Private area's container.
PRIVATE_KEY_PREFIX = "private-"
PLACE_KEY_PREFIX = "place-"
#: In a place's store: the folder it snapshots, so a store whose folder is gone is known.
_PLACE_ROOT = "place-root"
_PLACE_PREFIXES = (PLACE_KEY_PREFIX, PRIVATE_KEY_PREFIX)


@dataclass(frozen=True, slots=True)
class PrivateStores:
    """Where a private place's snapshots go: inside the Private area's container, so
    nothing of a private chat is written to the main volume."""

    #: The container's mount point; its stores are touched only while it is mounted.
    volume: Path
    #: The folder holding private chats' session folders.
    sessions: Path


class Checkpoints:
    """The snapshot stores, one per project or place, under ``store_dir``; a private
    place's under the Private area's container."""

    def __init__(
        self,
        store_dir: Path,
        *,
        max_file_bytes: int = MAX_KEPT_BYTES,
        private: PrivateStores | None = None,
    ) -> None:
        self._dir: Path = store_dir
        self._max: int = max_file_bytes
        self._private: PrivateStores | None = private
        #: Conversations forgotten while the Private area was closed, in memory only.
        self._pending_forgets: set[str] = set()
        self._locks: KeyedLocks[str] = KeyedLocks()
        self._begun: dict[str, set[_Begun]] = {}
        #: Runs that have ended with their ``after`` snapshots not yet all taken.
        self._ended: set[str] = set()

    def is_private(self, root: Path) -> bool:
        """Whether ``root`` is a place in the Private area's container."""
        return self._private is not None and root.is_relative_to(self._private.sessions)

    async def begin(self, run_id: str, turn: Turn, project_id: str, root: Path) -> None:
        """Snapshot ``root`` as ``turn``'s ``before`` unless the turn already has one, and
        remember to take its ``after`` when ``run_id`` ends."""
        begun = _Begun(turn, project_id, root)
        runs = self._begun.setdefault(run_id, set())
        if begun in runs:
            return
        async with self._locks.holding(project_id):
            store = await self._store(project_id)
            if await self._resolve(store, root, turn.ref("before")) is None:
                commit = await self._snapshot(store, root, turn)
                _ = await self._git(store, root, "update-ref", turn.ref("before"), commit)
        runs.add(begun)

    def mark_ended(self, run_id: str) -> None:
        """Note that ``run_id`` has ended, so a reader may take its ``after`` snapshots
        before :meth:`finish` gets to them."""
        if run_id in self._begun:
            self._ended.add(run_id)

    async def finish(self, run_id: str) -> None:
        """Take the ``after`` snapshot of everything ``run_id`` began that no reader took.

        Raises:
            CheckpointError: A snapshot failed. The rest are still taken; the failed one is
                never retried, as a later one would hold edits made since the run.
        """
        pending = self._begun.get(run_id, set())
        failure: CheckpointError | OSError | None = None
        try:
            for begun in list(pending):
                try:
                    async with self._locks.holding(begun.project_id):
                        if begun in pending:
                            # Before the attempt, so no reader retries one that fails.
                            pending.discard(begun)
                            await self._take_after(await self._store(begun.project_id), begun)
                except (CheckpointError, OSError) as exc:
                    failure = exc
        finally:
            self._drop_run(run_id)
        if failure is not None:
            raise failure

    def _drop_run(self, run_id: str) -> None:
        _ = self._begun.pop(run_id, None)
        self._ended.discard(run_id)

    async def _take_after(self, store: Path, begun: _Begun) -> None:
        commit = await self._snapshot(store, begun.root, begun.turn)
        _ = await self._git(store, begun.root, "update-ref", begun.turn.ref("after"), commit)

    async def _settle(self, store: Path, turn: Turn, project_id: str) -> bool:
        """Take the pending ``after`` snapshots of ``turn``'s ended runs in the project, under
        its lock; whether one of the turn's runs there is still running."""
        running = False
        for run_id, pending in list(self._begun.items()):
            for begun in [b for b in pending if b.turn == turn and b.project_id == project_id]:
                if run_id not in self._ended:
                    running = True
                    continue
                await self._take_after(store, begun)
                pending.discard(begun)
            if not pending and run_id in self._ended:
                self._drop_run(run_id)
        return running

    async def changes(self, turn: Turn, project_id: str, root: Path) -> list[TurnChange]:
        """What ``turn`` changed in the project, by path."""
        if not (self._path(project_id) / "HEAD").is_file():
            return []
        async with self._locks.holding(project_id):
            store = await self._store(project_id)
            _ = await self._settle(store, turn, project_id)
            pair = await self._pair(store, root, turn)
            if pair is None:
                return []
            rows = await self._diff(store, root, *pair)
        return [TurnChange(path, status) for path, status, _, _ in rows]

    async def put_back(self, turn: Turn, project_id: str, root: Path) -> RevertReport:
        """Restore every path ``turn`` changed that still holds what the turn left. A turn
        that never wrote to the project reports nothing; one whose snapshot of how it left
        the project is missing, or that is still running there, is skipped as ``*``."""
        report = RevertReport()
        if not (self._path(project_id) / "HEAD").is_file():
            return report
        async with self._locks.holding(project_id):
            store = await self._store(project_id)
            if await self._settle(store, turn, project_id):
                report.skipped.append(("*", "this turn is still running"))
                return report
            pair = await self._pair(store, root, turn)
            if pair is None:
                if await self._resolve(store, root, turn.ref("before")) is not None:
                    reason = "this turn has no snapshot of how it left these files"
                    report.skipped.append(("*", reason))
                return report
            before, _ = pair
            oversize = await self._oversize(store, root, before)
            for path, _, old, new in await self._diff(store, root, *pair):
                try:
                    reason = await self._restore(store, root, path, old, new, path in oversize)
                except OSError as exc:
                    reason = f"it could not be written: {exc.strerror or exc}"
                if reason is None:
                    report.reverted.append(path)
                else:
                    report.skipped.append((path, reason))
        return report

    async def forget(self, conversation_id: str) -> None:
        """Drop a deleted conversation's snapshots from every store, and the file contents
        only they held. Unreferenced objects younger than an hour stay: a command's
        before-and-after trees are held that way while it runs.

        The Private area's stores are reached only while it is open; a forget made while
        it is closed is held and carried out the next time they can be reached."""
        private_open = self._private is not None and os.path.ismount(self._private.volume)
        if self._private is not None and not private_open:
            self._pending_forgets.add(conversation_id)
        for store in self._all_stores(private=private_open):
            await self._forget_in(store, conversation_id)
        if private_open:
            for held in list(self._pending_forgets):
                for store in self._private_stores():
                    await self._forget_in(store, held)
                self._pending_forgets.discard(held)

    async def _forget_in(self, store: Path, conversation_id: str) -> None:
        prefix = f"refs/turns/{_REF_UNSAFE.sub('_', conversation_id)}/"
        async with self._locks.holding(store.stem):
            # A stop during `git init` leaves a folder that holds nothing yet.
            if not (store / "HEAD").is_file():
                return
            out = await self._git(store, None, "for-each-ref", "--format=%(refname)", prefix)
            refs = out.decode().split()
            for ref in refs:
                _ = await self._git(store, None, "update-ref", "-d", ref)
            if refs:
                _ = await self._git(store, None, "prune", "--expire=1.hour.ago")

    def _all_stores(self, *, private: bool) -> list[Path]:
        main = list(self._dir.glob("*.git")) if self._dir.is_dir() else []
        return main + (self._private_stores() if private else [])

    def _private_stores(self) -> list[Path]:
        if self._private is None:
            return []
        folder = self._private.volume / "checkpoints"
        return list(folder.glob("*.git")) if folder.is_dir() else []

    def _path(self, project_id: str) -> Path:
        name = f"{_REF_UNSAFE.sub('_', project_id)}.git"
        if project_id.startswith(PRIVATE_KEY_PREFIX):
            if self._private is None or not os.path.ismount(self._private.volume):
                # Never onto the bare mount point, which is the main disk while closed.
                raise CheckpointError("the Private area is closed")
            return self._private.volume / "checkpoints" / name
        return self._dir / name

    async def _store(self, project_id: str) -> Path:
        store = self._path(project_id)
        if not (store / "HEAD").is_file():
            if self._in_private(store):
                # Folder by folder, inside a mount checked just now: `parents=True` would
                # build them on the bare mount point if the area closed in between.
                self._check_mounted(store)
                store.parent.mkdir(exist_ok=True)
                store.mkdir(exist_ok=True)
            else:
                store.mkdir(parents=True, exist_ok=True)
            _ = await self._git(store, None, "init", "-q", "--bare", str(store))
        return store

    def _in_private(self, store: Path) -> bool:
        return self._private is not None and store.is_relative_to(self._private.volume)

    def _check_mounted(self, store: Path) -> None:
        """Refuse a private store while the area is closed: its path is then the main disk."""
        if self._private is not None and not os.path.ismount(self._private.volume):
            raise CheckpointError(f"the Private area is closed, so {store.name} is not open")

    async def tree(self, store_key: str, root: Path) -> Snapshot:
        """``root`` as it is now, as a tree in the store keyed ``store_key``, with no ref
        kept to it: the point a command's changes are read from."""
        fresh = not (self._path(store_key) / "HEAD").is_file()
        async with self._locks.holding(store_key):
            store = await self._store(store_key)
            # Places only: a project's folder can be missing for a while (a drive not
            # mounted) without its history being anyone's to drop.
            marker = store / _PLACE_ROOT
            if store_key.startswith(_PLACE_PREFIXES) and not marker.is_file():
                _ = marker.write_text(str(root))
            tree, _, inodes = await self._tree(store, root)
        if fresh and store_key.startswith(PRIVATE_KEY_PREFIX):
            # A place newly in the Private area was just filed there; its folder's
            # snapshots on the main volume are now an orphan's.
            await self.drop_orphans()
        return Snapshot(tree, inodes)

    async def drop_orphans(self) -> None:
        """Delete every place store whose folder is gone: a deleted chat's session, or one
        filed into the Private area. Their snapshots hold that folder's files and no
        conversation's ref, so nothing else ever removes them."""
        private_open = self._private is not None and os.path.ismount(self._private.volume)
        for store in self._all_stores(private=private_open):
            try:
                root = Path((store / _PLACE_ROOT).read_text())
            except OSError:
                continue
            if root.exists():
                continue
            async with self._locks.holding(store.stem):
                await asyncio.to_thread(shutil.rmtree, store, True)

    async def changes_between(
        self, store_key: str, root: Path, before: str, after: str
    ) -> list[FileChange]:
        """Each file that differs between two of :meth:`tree`'s snapshots, with both sides."""
        async with self._locks.holding(store_key):
            store = await self._store(store_key)
            changes: list[FileChange] = []
            for path, status, old, new in await self._diff(store, root, before, after):
                changes.append(
                    FileChange(
                        path=path,
                        status=status,
                        before=await self._blob(store, old),
                        after=await self._blob(store, new),
                    )
                )
            return changes

    async def _blob(self, store: Path, entry: _Entry) -> bytes | None:
        if entry.blob is None or entry.mode == _SYMLINK_MODE:
            return None
        return await self._git(store, None, "cat-file", "blob", entry.blob)

    async def _snapshot(self, store: Path, root: Path, turn: Turn) -> str:
        tree, oversize, _ = await self._tree(store, root)
        message = f"{turn.conversation_id} {turn.prompt_id or ''}".strip()
        if oversize:
            message += f"\n\n{_OVERSIZE_HEADER}\n" + "\n".join(sorted(oversize))
        commit = await self._git(store, root, "commit-tree", tree, "-m", message)
        return commit.decode().strip()

    async def _tree(self, store: Path, root: Path) -> tuple[str, list[str], dict[str, int]]:
        wanted, oversize, inodes = await asyncio.to_thread(_walk, root, self._max)
        indexed = await self._git(store, root, "ls-files", "-z")
        stale = set(indexed.decode("utf-8", "surrogateescape").split("\0")) - set(wanted) - {""}
        from_stdin = ("--pathspec-from-file=-", "--pathspec-file-nul")
        if stale:
            rm = ("rm", "--cached", "-q", "--ignore-unmatch", *from_stdin)
            _ = await self._git(store, root, *rm, stdin=_nul(stale))
        if wanted:
            _ = await self._git(store, root, "add", "-f", *from_stdin, stdin=_nul(wanted))
        tree = (await self._git(store, root, "write-tree")).decode().strip()
        return tree, oversize, inodes

    async def _resolve(self, store: Path, root: Path, ref: str) -> str | None:
        try:
            out = await self._git(store, root, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}")
        except CheckpointError:
            return None
        return out.decode().strip() or None

    async def _pair(self, store: Path, root: Path, turn: Turn) -> tuple[str, str] | None:
        before = await self._resolve(store, root, turn.ref("before"))
        after = await self._resolve(store, root, turn.ref("after"))
        return (before, after) if before is not None and after is not None else None

    async def _oversize(self, store: Path, root: Path, commit: str) -> set[str]:
        body = (await self._git(store, root, "log", "-1", "--format=%B", commit)).decode()
        _, found, listed = body.partition(f"{_OVERSIZE_HEADER}\n")
        return set(listed.split("\n")) - {""} if found else set()

    async def _diff(
        self, store: Path, root: Path, before: str, after: str
    ) -> list[tuple[str, ChangeStatus, _Entry, _Entry]]:
        raw = await self._git(store, root, "diff-tree", "-r", "-z", "--no-renames", before, after)
        fields = raw.decode("utf-8", "surrogateescape").split("\0")
        rows: list[tuple[str, ChangeStatus, _Entry, _Entry]] = []
        for meta, path in zip(fields[0::2], fields[1::2], strict=False):
            if not meta.startswith(":"):
                continue
            old_mode, new_mode, old_blob, new_blob, code = meta[1:].split(" ")
            status = _STATUS.get(code[:1], "modified")
            rows.append((path, status, _entry(old_mode, old_blob), _entry(new_mode, new_blob)))
        return rows

    async def _restore(
        self, store: Path, root: Path, rel: str, old: _Entry, new: _Entry, oversize: bool
    ) -> str | None:
        if parts_of(rel) is None:
            return "its path leads outside the project"
        try:
            if await asyncio.to_thread(_blob_id, root, rel) != new.blob:
                return "it has changed since this turn last wrote it"
            if old.blob is None:
                if oversize:
                    return "it was too large to keep a copy of"
                await asyncio.to_thread(_remove, root, rel)
                return None
            content = await self._git(store, root, "cat-file", "blob", old.blob)
            await asyncio.to_thread(_write, root, rel, content, old.mode)
        except LinkRefused:
            return "a folder on its path is a link"
        return None

    async def _git(
        self, store: Path, root: Path | None, *args: str, stdin: bytes | None = None
    ) -> bytes:
        """``git`` on ``store``, with ``root`` as its work tree; None for a store-only call."""
        if self._in_private(store):
            self._check_mounted(store)
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(store),
            "LANG": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_LITERAL_PATHSPECS": "1",
            "GIT_AUTHOR_NAME": COMMIT_NAME,
            "GIT_AUTHOR_EMAIL": COMMIT_EMAIL,
            "GIT_COMMITTER_NAME": COMMIT_NAME,
            "GIT_COMMITTER_EMAIL": COMMIT_EMAIL,
        }
        if root is not None:
            env |= {
                "GIT_DIR": str(store),
                "GIT_WORK_TREE": str(root),
                "GIT_INDEX_FILE": str(store / "index"),
            }
        pins = ("-c", "core.autocrlf=false", "-c", "core.safecrlf=false")
        feed = asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL
        try:
            proc = await asyncio.create_subprocess_exec(
                "git",
                *GIT_ARG_PINS,
                *pins,
                *args,
                cwd=str(root if root is not None and root.is_dir() else store),
                env=env,
                stdin=feed,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise CheckpointError(f"git could not start: {exc}") from exc
        out, err = await proc.communicate(stdin)
        if proc.returncode:
            raise CheckpointError(err.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
        return out


def _entry(mode: str, blob: str) -> _Entry:
    return _Entry(mode, None if set(blob) == {"0"} else blob)


def _nul(paths: set[str] | list[str]) -> bytes:
    return b"".join(p.encode("utf-8", "surrogateescape") + b"\0" for p in sorted(paths))


def _own_repository(root: Path, folder: Path) -> bool:
    """Whether ``folder`` is left to a repository of its own: a nested clone (a `.git`
    folder) or a submodule of the checkout. A `.git` file pointing anywhere else is the
    agent's to write, and would otherwise take the folder out of every snapshot."""
    dot_git = folder / ".git"
    try:
        info = dot_git.lstat()
    except OSError:
        return False
    if stat.S_ISDIR(info.st_mode):
        return True
    return stat.S_ISREG(info.st_mode) and is_own_submodule(root, dot_git)


def _walk(root: Path, max_bytes: int) -> tuple[list[str], list[str], dict[str, int]]:
    """Every file and symlink under ``root`` to snapshot, those over ``max_bytes``, and each
    one's inode."""
    wanted: list[str] = []
    oversize: list[str] = []
    inodes: dict[str, int] = {}
    for directory, dirs, files in root.walk():
        rel_dir = directory.relative_to(root)
        dirs[:] = [
            d
            for d in dirs
            if d not in _NOT_SNAPSHOTTED
            and d not in REGENERABLE
            and not _own_repository(root, directory / d)
        ]
        # Unfollowed, a symlinked folder is listed here and snapshotted as the link.
        for name in files:
            if name == ".git":
                continue
            try:
                info = (directory / name).lstat()
            except OSError:
                continue
            rel = (rel_dir / name).as_posix()
            inodes[rel] = info.st_ino
            if stat.S_ISLNK(info.st_mode):
                wanted.append(rel)
            elif stat.S_ISREG(info.st_mode):
                (wanted if info.st_size <= max_bytes else oversize).append(rel)
    return wanted, oversize, inodes


def _blob_id(root: Path, rel: str) -> str | None:
    """The git blob id of what ``rel`` holds now, or None when nothing is there."""
    try:
        info = stat_within(root, rel)
    except FileNotFoundError:
        return None
    except OSError:
        return "not-a-file"
    if stat.S_ISLNK(info.st_mode):
        data = link_text(root, rel).encode("utf-8", "surrogateescape")
    elif stat.S_ISREG(info.st_mode):
        data = read_file(root, rel)[0]
    else:
        return "not-a-file"
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _write(root: Path, rel: str, content: bytes, mode: str) -> None:
    if mode == "120000":
        make_link(root, rel, content.decode("utf-8", "surrogateescape"))
        return
    with suppress(FileNotFoundError):
        if stat.S_ISLNK(stat_within(root, rel).st_mode):
            remove_within(root, rel)
    write_file(root, rel, content, executable=mode == "100755")


def _remove(root: Path, rel: str) -> None:
    with suppress(FileNotFoundError):
        remove_within(root, rel)
    remove_empty_dirs(root, rel)
