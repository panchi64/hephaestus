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
import shutil
from collections.abc import Awaitable, Callable, Mapping, Sequence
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
        for kind in DRAFT_KINDS:
            (self.drafts / kind).mkdir(parents=True, exist_ok=True)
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


class FileDrafts:
    """Drafts that are one ``<name>.md`` each in a folder the agent's computer writes, so
    every read follows no link (``services/home/reads.py``)."""

    def __init__(self, root: Path, *, max_bytes: int) -> None:
        self._root: Path = root
        self._max_bytes: int = max_bytes

    def names(self) -> list[str]:
        try:
            entries = list(os.scandir(self._root))
        except FileNotFoundError:
            return []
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
        found = read_within(self._root, f"{name}.md") if _plain(name) else None
        if found is None or len(found[0]) > self._max_bytes:
            raise NotFoundError(f"no readable draft named {name!r}")
        try:
            return found[0].decode("utf-8")
        except UnicodeDecodeError:
            raise NotFoundError(f"the draft {name!r} is not UTF-8 text") from None

    def discard(self, name: str) -> None:
        if not _plain(name):
            raise NotFoundError(f"no draft named {name!r}")
        try:
            (self._root / f"{name}.md").unlink()
        except FileNotFoundError:
            raise NotFoundError(f"no draft named {name!r}") from None


class FolderDrafts:
    """Drafts that are one folder each, of files at paths within it, in a folder the
    agent's computer writes, so every read follows no link."""

    def __init__(self, root: Path, *, max_bytes: int) -> None:
        self._root: Path = root
        self._max_bytes: int = max_bytes

    def names(self) -> list[str]:
        try:
            entries = list(os.scandir(self._root))
        except FileNotFoundError:
            return []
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
        folder = self._folder(name)
        files: dict[str, bytes] = {}
        total = 0
        for current, dirs, names in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for file_name in names:
                if file_name.startswith("."):
                    continue
                rel = os.path.relpath(Path(current) / file_name, folder)
                found = read_within(folder, rel)
                if found is None:
                    continue
                total += len(found[0])
                if total > self._max_bytes:
                    raise NotFoundError(f"the draft {name!r} is over the size limit")
                files[rel] = found[0]
        return files

    def discard(self, name: str) -> None:
        shutil.rmtree(self._folder(name))

    def _folder(self, name: str) -> Path:
        folder = self._root / name
        if not _plain(name) or folder.is_symlink() or not folder.is_dir():
            raise NotFoundError(f"no draft named {name!r}")
        return folder


def _plain(name: str) -> bool:
    return bool(name) and "/" not in name and "\0" not in name and not name.startswith(".")


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
