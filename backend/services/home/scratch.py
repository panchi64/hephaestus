"""Each conversation's own folder on the host: ``~/session`` to the agent."""

from __future__ import annotations

import asyncio
import os
import shutil
import stat
from collections.abc import Collection, Iterable
from pathlib import Path

from core.exceptions import PrivateAreaLocked
from services.sandbox.base import SandboxError, safe_key
from services.sandbox.walk import walk_files

from .within import read_file, read_within, stat_within, write_file


class HostFiles:
    """Files in a host folder, as staging reads and writes them. A staged filename is
    operator content, so every path is held inside the folder."""

    def __init__(self, root: Path) -> None:
        self._root: Path = root

    def ensure_workspace(self) -> Path:
        self._root.mkdir(parents=True, exist_ok=True)
        return self._root

    def read_file(self, relpath: str) -> bytes:
        try:
            return read_file(self._root, relpath)[0]
        except OSError as exc:
            raise SandboxError(f"no such file in the workspace: {relpath!r}") from exc

    def write_file(self, relpath: str, content: bytes) -> None:
        try:
            write_file(self.ensure_workspace(), relpath, content)
        except OSError as exc:
            raise SandboxError(f"can't write {relpath!r} in the workspace: {exc}") from exc

    def collect_text_files(
        self, excludes: Collection[str], *, max_file_bytes: int = 262_144, max_files: int = 2000
    ) -> dict[str, bytes]:
        """The folder's UTF-8 text files (relpath → bytes) for a history snapshot, minus
        those over ``max_file_bytes``. Synchronous file IO; call off the event loop."""
        if not self._root.exists():
            return {}
        files: dict[str, bytes] = {}
        for rel, _ in walk_files(self._root, excludes):
            if len(files) >= max_files:
                return files
            try:
                if stat_within(self._root, rel).st_size > max_file_bytes:
                    continue
            except OSError:
                continue
            found = read_within(self._root, rel)
            if found is None or found[1].st_size > max_file_bytes:
                continue
            data = found[0]
            if b"\x00" in data:
                continue  # a NUL is valid UTF-8, so the decode below wouldn't catch it
            try:
                _ = data.decode("utf-8")
            except UnicodeDecodeError:
                continue
            files[rel] = data
        return files


class ScratchDirs:
    """Every conversation's session folder: under ``root``, or, for a thread in the Private
    area, under ``private_root`` in the private container, which exists only while it is
    mounted."""

    def __init__(
        self, root: Path, *, excludes: tuple[str, ...] = (), private_root: Path | None = None
    ) -> None:
        self._root: Path = root
        self._excludes: tuple[str, ...] = excludes
        self._private_root: Path | None = private_root
        self._private: set[str] = set()
        self._private_open: bool = False

    @property
    def root(self) -> Path:
        return self._root

    @property
    def walk_excludes(self) -> tuple[str, ...]:
        """What a walk of a scratch skips: virtualenvs, caches, ``.git``."""
        return self._excludes

    def is_private(self, key: str) -> bool:
        return key in self._private

    def private_keys(self) -> frozenset[str]:
        return frozenset(self._private)

    def sessions_root(self, *, private: bool) -> Path | None:
        """The folder holding every ordinary session's folder, or every private one's; None
        for the private ones while the container is closed."""
        if not private:
            return self._root
        return self._private_root if self._private_open else None

    def file(self, keys: Iterable[str], private: bool) -> None:
        """Record threads filed in or out of the Private area; :meth:`settle` moves their
        folders."""
        if private:
            self._private.update(keys)
        else:
            self._private.difference_update(keys)

    def strays(self) -> bool:
        """Whether a private thread's folder sits among the ordinary ones."""
        private = {safe_key(key) for key in self._private}
        return any(child.name in private for child in _children(self._root))

    def opened_private(self, is_open: bool) -> None:
        self._private_open = is_open

    def settle(self) -> None:
        """Move each folder that sits on the wrong side of the Private area to the other.
        Synchronous file IO, and only while the container is open."""
        if self._private_root is None or not self._private_open:
            return
        private = {safe_key(key) for key in self._private}
        for plain in _children(self._root):
            if plain.name in private:
                _move(plain, self._private_root / plain.name)
        for sealed in _children(self._private_root):
            if sealed.name not in private:
                _move(sealed, self._root / sealed.name)

    def path(self, key: str) -> Path:
        """Raises ``PrivateAreaLocked`` for a private thread while the container is closed."""
        if key in self._private:
            root = self.sessions_root(private=True)
            if root is None:
                raise PrivateAreaLocked
            return root / safe_key(key)
        return self._root / safe_key(key)

    def acquire(self, key: str) -> HostFiles:
        return HostFiles(self.path(key))

    def settled_workspace(self, key: str) -> Path | None:
        """This key's scratch if it is already on disk; creates nothing."""
        path = self.path(key)
        return path if path.is_dir() else None

    async def purge(self, key: str) -> None:
        await asyncio.to_thread(shutil.rmtree, self.path(key), True)


def _children(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return [child for child in root.iterdir() if child.is_dir() and not child.is_symlink()]


def _move(source: Path, target: Path) -> None:
    """Moves a session folder across the Private area's edge, keeping only its folders and
    regular files: a FIFO the agent planted would hold the copy open, and a link would
    copy what it points at."""
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(source, target)
        return
    except OSError:
        pass
    _ = shutil.copytree(source, target, ignore=_not_files, copy_function=_copy_regular)
    shutil.rmtree(source)


def _not_files(folder: str, names: list[str]) -> set[str]:
    kept = (stat.S_ISDIR, stat.S_ISREG)
    skipped: set[str] = set()
    for name in names:
        try:
            mode = os.lstat(os.path.join(folder, name)).st_mode
        except OSError:
            skipped.add(name)
            continue
        if not any(kind(mode) for kind in kept):
            skipped.add(name)
    return skipped


def _copy_regular(source: str, target: str) -> None:
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return
        with open(target, "wb") as out:
            shutil.copyfileobj(file, out)
