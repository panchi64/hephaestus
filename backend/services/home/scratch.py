"""Each conversation's own folder on the host: ``~/session`` to the agent."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Collection, Iterable
from pathlib import Path

from core.exceptions import PrivateAreaLocked
from services.sandbox.base import SandboxError, safe_key
from services.sandbox.walk import walk_files

from .within import PARKED_PREFIX, move_out, read_file, read_within, stat_within, write_file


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
        # Every thread filed so far, and whether it is private.
        self._filed: dict[str, bool] = {}
        self._purged: set[str] = set()
        self._private_open: bool = False

    @property
    def root(self) -> Path:
        return self._root

    @property
    def walk_excludes(self) -> tuple[str, ...]:
        """What a walk of a scratch skips: virtualenvs, caches, ``.git``."""
        return self._excludes

    def is_private(self, key: str) -> bool:
        return self._filed.get(key, False)

    def private_keys(self) -> frozenset[str]:
        return frozenset(key for key, private in self._filed.copy().items() if private)

    def sessions_root(self, *, private: bool) -> Path | None:
        """The folder holding every ordinary session's folder, or every private one's; None
        for the private ones while the container is closed."""
        if not private:
            return self._root
        return self._private_root if self._private_open else None

    def file(self, keys: Iterable[str], private: bool) -> None:
        """Record existing threads as in or out of the Private area; :meth:`settle` moves their
        folders. Every stored thread must be filed before the container first opens, since a
        folder in it that belongs to no filed thread is deleted."""
        for key in keys:
            self._filed[key] = private
            self._purged.discard(key)

    def strays(self) -> bool:
        """Whether a private thread's folder sits among the ordinary ones."""
        private = {safe_key(key) for key in self.private_keys()}
        return any(child.name in private for child in _children(self._root))

    def opened_private(self, is_open: bool) -> None:
        self._private_open = is_open

    def settle(self) -> None:
        """Move each folder that sits on the wrong side of the Private area to the other, and
        delete those in the container whose thread is gone. Synchronous file IO, and only
        while the container is open."""
        if self._private_root is None or not self._private_open:
            return
        private = {safe_key(key) for key in self.private_keys()}
        for plain in _children(self._root):
            if plain.name in private:
                _move(plain, self._private_root / plain.name)
        sealed_folders = _children(self._private_root)
        # Read after the listing: a thread is filed before its folder is made, so one created
        # meanwhile is never taken for a deleted thread's.
        filed, purged = self._filed.copy(), self._purged.copy()
        sides = {safe_key(key): private for key, private in filed.items() if key not in purged}
        for sealed in sealed_folders:
            if sealed.name.startswith(PARKED_PREFIX):
                continue
            is_private = sides.get(sealed.name)
            if is_private is None:
                shutil.rmtree(sealed, ignore_errors=True)
            elif not is_private:
                _move(sealed, self._root / sealed.name)

    def path(self, key: str) -> Path:
        """Raises ``PrivateAreaLocked`` for a private thread while the container is closed."""
        if self.is_private(key):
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
        """Delete a deleted thread's folder. One in the closed container goes when it opens."""
        self._purged.add(key)
        if self.is_private(key) and not self._private_open:
            return
        await asyncio.to_thread(shutil.rmtree, self.path(key), True)


def _children(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return [child for child in root.iterdir() if child.is_dir() and not child.is_symlink()]


def _move(source: Path, target: Path) -> None:
    """Moves a session folder across the Private area's edge by fds alone: the VM writes
    in it, so a link is never followed and a FIFO is left behind rather than read."""
    if target.exists():
        return
    move_out(source.parent, source.name, target)
