"""The published library as files: what the operator published, written out where the
agent's computer mounts it read-only (``~/skills`` and the like).

The sealed stores stay the record and the trust boundary; these folders are a projection
of them, rewritten in place when what is published changes. In place, file by file,
because a running VM holds the folder mounted: replacing the folder itself would leave the
mount on the old one.
"""

from __future__ import annotations

import asyncio
import logging
import os
import posixpath
import shutil
import stat
from collections.abc import Awaitable, Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from core.exceptions import NotFoundError
from services.home.reads import read_within
from services.sandbox.base import SandboxError, contained_path

logger = logging.getLogger(__name__)

#: One published item: its folder name, and its files by path within it.
type Bundles = Mapping[str, Sequence[tuple[str, bytes]]]

#: What a draft can be, one folder each under the drafts folder.
DRAFT_KINDS = ("skills", "agents", "plugins", "routines")


@dataclass(frozen=True, slots=True)
class LibraryFolders:
    """Where the published library is written out, and where the agent drafts."""

    library: Path
    drafts: Path

    @property
    def skills(self) -> Path:
        return self.library / "skills"

    @property
    def agents(self) -> Path:
        return self.library / "agents"

    @property
    def plugins(self) -> Path:
        return self.library / "plugins"

    @property
    def routines(self) -> Path:
        return self.library / "routines"

    def ensure_drafts(self) -> Path:
        """The drafts folder, with a real folder per kind; a link in place of one is
        removed (the agent's computer can plant one)."""
        for kind in DRAFT_KINDS:
            folder = self.drafts / kind
            if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
                folder.unlink()
            folder.mkdir(parents=True, exist_ok=True)
        return self.drafts


def sync_tree(root: Path, bundles: Bundles) -> None:
    """Make ``root`` hold exactly ``bundles``: one folder per name, each with its files.

    Only what changed is written, and anything else under ``root`` is removed. A name or a
    path that would land outside its folder is skipped.
    """
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    wanted: dict[Path, bytes] = {}
    for name, files in bundles.items():
        try:
            folder = contained_path(root, name)
        except SandboxError:
            continue
        for rel, data in files:
            try:
                wanted[contained_path(folder, rel)] = data
            except SandboxError:
                continue
    _sync(root, wanted)


def sync_files(root: Path, files: Mapping[str, bytes]) -> None:
    """Make ``root`` hold exactly ``files``, by name, and nothing else."""
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    wanted: dict[Path, bytes] = {}
    for name, data in files.items():
        try:
            wanted[contained_path(root, name)] = data
        except SandboxError:
            continue
    _sync(root, wanted)


def _sync(root: Path, wanted: Mapping[Path, bytes]) -> None:
    for path, data in wanted.items():
        if path.is_file() and not path.is_symlink() and path.read_bytes() == data:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.is_dir():
            _remove(path)
        _ = path.write_bytes(data)
    keep_dirs = {parent for path in wanted for parent in path.parents if parent != root}
    for current, dirs, files in os.walk(root, topdown=False):
        here = Path(current)
        for name in files:
            path = here / name
            if path not in wanted:
                path.unlink()
        for name in dirs:
            path = here / name
            if path.is_symlink():
                path.unlink()
            elif path not in keep_dirs:
                _remove(path)


class LibraryWriter:
    """Rewrites one library folder after each change to what is published.

    ``write`` brings the folder in line for an owner. A store's change listener calls
    :meth:`changed`, which can't wait, so the rewrite runs as a task; rewrites never
    overlap.
    """

    def __init__(self, what: str, write: Callable[[str], Awaitable[object]]) -> None:
        self._what: str = what
        self._write: Callable[[str], Awaitable[object]] = write
        self._lock: asyncio.Lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    async def refresh(self, owner_id: str) -> None:
        async with self._lock:
            _ = await self._write(owner_id)

    def changed(self, owner_id: str) -> None:
        task = asyncio.get_running_loop().create_task(self._refresh_logged(owner_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def settle(self) -> None:
        """Wait for every rewrite in flight."""
        while self._tasks:
            _ = await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _refresh_logged(self, owner_id: str) -> None:
        try:
            await self.refresh(owner_id)
        except Exception:
            logger.warning("could not write the published %s out", self._what, exc_info=True)


class _KindFolder:
    """One kind's folder under the drafts folder. The agent's computer writes the kind
    folder but not the drafts folder itself, its mount point, so every operation starts at
    the drafts folder and opens the kind with no link followed (``services/home/reads.py``).
    """

    def __init__(self, drafts: Path, kind: str, *, max_bytes: int) -> None:
        self._drafts: Path = drafts
        self._kind: str = kind
        self._max_bytes: int = max_bytes

    @contextmanager
    def _opened(self) -> Generator[int]:
        """The kind folder's fd. Raises ``OSError`` when it is missing or a link."""
        base = os.open(self._drafts, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fd = os.open(self._kind, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=base)
        finally:
            os.close(base)
        try:
            yield fd
        finally:
            os.close(fd)

    def _entries(self) -> list[os.DirEntry[str]]:
        try:
            with self._opened() as fd, os.scandir(fd) as entries:
                return list(entries)
        except OSError:
            return []

    def _read(self, rel: str) -> bytes | None:
        found = read_within(self._drafts, f"{self._kind}/{rel}")
        return found[0] if found is not None else None


class FileDrafts(_KindFolder):
    """Drafts that are one ``<name>.md`` each."""

    def names(self) -> list[str]:
        entries = self._entries()
        return sorted(
            entry.name.removesuffix(".md")
            for entry in entries
            if entry.name.endswith(".md")
            and not entry.name.startswith(".")
            and entry.is_file(follow_symlinks=False)
        )

    def read(self, name: str) -> str:
        """The draft's text.

        Raises:
            NotFoundError: there is no such draft, it is over the size limit, or it isn't
                UTF-8 text.
        """
        data = self._read(f"{name}.md") if _plain(name) else None
        if data is None or len(data) > self._max_bytes:
            raise NotFoundError(f"no readable draft named {name!r}")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise NotFoundError(f"the draft {name!r} is not UTF-8 text") from None

    def discard(self, name: str) -> None:
        if not _plain(name):
            raise NotFoundError(f"no draft named {name!r}")
        try:
            with self._opened() as fd:
                os.unlink(f"{name}.md", dir_fd=fd)
        except OSError:
            raise NotFoundError(f"no draft named {name!r}") from None


class FolderDrafts(_KindFolder):
    """Drafts that are one folder each, of files at paths within it."""

    def names(self) -> list[str]:
        entries = self._entries()
        return sorted(
            entry.name
            for entry in entries
            if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False)
        )

    def read(self, name: str) -> dict[str, bytes]:
        """The draft's files by path within it; hidden files and folders are left out.

        Raises:
            NotFoundError: there is no such draft, or it is over the size limit.
        """
        files: dict[str, bytes] = {}
        total = 0
        if not _plain(name):
            raise NotFoundError(f"no draft named {name!r}")
        try:
            with self._opened() as fd:
                if not _is_folder(fd, name):
                    raise NotFoundError(f"no draft named {name!r}")
                # fwalk follows no link and reads each folder through an fd it opened.
                for current, dirs, names, _ in os.fwalk(name, dir_fd=fd):
                    dirs[:] = [d for d in dirs if not d.startswith(".")]
                    for file_name in names:
                        if file_name.startswith("."):
                            continue
                        rel = posixpath.relpath(posixpath.join(current, file_name), name)
                        data = self._read(f"{name}/{rel}")
                        if data is None:
                            continue
                        total += len(data)
                        if total > self._max_bytes:
                            raise NotFoundError(f"the draft {name!r} is over the size limit")
                        files[rel] = data
        except OSError:
            raise NotFoundError(f"no draft named {name!r}") from None
        return files

    def discard(self, name: str) -> None:
        if not _plain(name):
            raise NotFoundError(f"no draft named {name!r}")
        try:
            with self._opened() as fd:
                if not _is_folder(fd, name):
                    raise NotFoundError(f"no draft named {name!r}")
                shutil.rmtree(name, dir_fd=fd)
        except OSError:
            raise NotFoundError(f"no draft named {name!r}") from None


def _is_folder(dir_fd: int, name: str) -> bool:
    try:
        return stat.S_ISDIR(os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mode)
    except OSError:
        return False


def _plain(name: str) -> bool:
    return bool(name) and "/" not in name and "\0" not in name and not name.startswith(".")


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
