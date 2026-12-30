"""The file side of the agent's home, as a Pydantic AI workspace backend.

Every place the home holds is a host directory (a mount). A virtual path is read by
``paths.parse`` and its file operation runs on that mount's directory through
:mod:`.within`, which follows no link. **This class is the containment boundary**: the VM
can swap any folder for a link to a host path, so no operation resolves one, and a write
needs a writable mount.

The home's own structure (``~``, ``~/projects``, …) is virtual: it can be listed and
stat'ed, and refuses reads and writes like a directory the agent does not own.
"""

from __future__ import annotations

import asyncio
import posixpath
import stat
import threading
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from pydantic_ai.workspaces import FileEntry, WorkspaceRef
from pydantic_ai.workspaces.protocol import WorkspaceReadOnlyError

from core.diagnostics import render_tool_error
from core.keyed_locks import KeyedLocks

from .git_watch import completes_bare_repo, is_bare_repo, is_git_dir_name, names_bare_part
from .paths import (
    GROUPS,
    HOME,
    SESSION,
    SINGLE,
    HomePath,
    HomePathError,
    Place,
    absolute,
    folded,
    parse,
)
from .within import (
    exists_within,
    list_within,
    make_dirs,
    read_file,
    remove_within,
    stat_within,
    write_file,
)

#: The session folder's record the platform rewrites each turn (`home/transcripts.py`).
HISTORY = ".history"

#: Held while a file or folder named like a part of a bare repository is made.
_MAKING = threading.Lock()


@dataclass(frozen=True, slots=True)
class Mount:
    """One place in the home, on its host directory."""

    place: Place
    root: Path
    writable: bool
    #: The registered project a project or worktree place is of; None for any other place.
    project_id: str | None = None
    #: A worktree's project's common git directory, found from the project's root. It holds
    #: what the worktree's `.git` file names, and the machine binds it read-only there.
    git_dir: Path | None = None
    #: A folder the operator gave this thread (``thread_folders.py``). It can be any size, so
    #: it is never snapshotted, and only the operator changes what the thread may do there.
    added: bool = False


class HomeBackend:
    """Implements ``WorkspaceBackend``, ``SupportsFilesystem`` and ``SupportsRealpath``."""

    def __init__(
        self,
        mounts: Iterable[Mount],
        *,
        key: str,
        working_dir: str = HOME,
        default: Place = SESSION,
    ) -> None:
        """``default`` is the place a path lands in when it names no group of the home,
        so ``notes.md`` from the home is ``~/session/notes.md``, or the thread's project."""
        self._mounts: dict[Place, Mount] = {mount.place: mount for mount in mounts}
        self._file_locks: KeyedLocks[Path] = KeyedLocks()
        self._ref: WorkspaceRef = WorkspaceRef(provider="hephaestus-home", id=key)
        self._working_dir: str = working_dir
        self._default: Place = default

    @property
    def ref(self) -> WorkspaceRef:
        return self._ref

    @property
    def mounts(self) -> Sequence[Mount]:
        return list(self._mounts.values())

    async def working_dir(self) -> str:
        return self._working_dir

    def _regroup(self, path: str) -> str:
        """``path`` moved into the default place when it names no group of the home."""
        normal = absolute(path, cwd=self._working_dir)
        if not normal.startswith(f"{HOME}/"):
            return path
        head = normal[len(HOME) + 1 :].split("/", 1)[0]
        return path if head in GROUPS else self._default.path + normal[len(HOME) :]

    def spell(self, path: str) -> str:
        """``path`` as the absolute home path an operation on it acts on."""
        return absolute(self._regroup(path), cwd=self._working_dir)

    def _virtual_children(self, path: str) -> list[str] | None:
        """The names in a virtual directory of the home, or None when ``path`` is not one."""
        if path == HOME:
            return list(GROUPS)
        group = path.removeprefix(f"{HOME}/")
        if path.startswith(f"{HOME}/") and group in GROUPS and group not in SINGLE:
            return sorted(p.name for p in self._mounts if p.kind == group)
        return None

    def _host(self, path: str) -> tuple[Mount, HomePath]:
        """The mount a virtual path is in, and the path parsed."""
        try:
            target = parse(self._regroup(path), cwd=self._working_dir)
        except HomePathError as exc:
            # A `ValueError` is what the file tools hand back to the model to correct.
            hints = [exc.hint] if exc.hint else []
            raise ValueError(render_tool_error(str(exc), hints=hints)) from exc
        mount = self._mounts.get(target.place)
        if mount is None:
            raise FileNotFoundError(f"there is no {target.place.path} in your home")
        return mount, target

    def _writable(self, path: str) -> tuple[Mount, HomePath]:
        mount, target = self._host(path)
        if not mount.writable:
            raise WorkspaceReadOnlyError(
                f"{mount.place.path} is read-only to you here; writing to it needs the "
                + "operator's approval"
            )
        # Case-insensitive: the operator's disk is, so `.History` is the same folder.
        if target.place == SESSION and folded(target.rel.split("/", 1)[0]) == HISTORY:
            raise WorkspaceReadOnlyError(
                f"{SESSION.path}/{HISTORY} is the platform's record of this conversation"
            )
        # The backend's own git runs on the host and would run filters a written config
        # names; a `.git` file would point it at such a config. No operation follows a
        # link, so a link can't reach one under another name.
        if any(is_git_dir_name(part) for part in target.rel.split("/")):
            raise WorkspaceReadOnlyError(
                f"{target.path} is git's own state, which the file tools don't change; "
                + "change it with `git` in the shell"
            )
        # A bare repository's config runs commands too, and its folder can have any name. The
        # machine's own lock on it doesn't hold for a write made from the host.
        inside = mount.root
        for part in target.rel.split("/"):
            inside = inside / part
            if is_bare_repo(inside):
                raise WorkspaceReadOnlyError(
                    f"{target.path} is in a bare git repository, which the file tools don't change"
                )
        return mount, target

    async def _make(self, mount: Mount, target: HomePath, make: Callable[[], None]) -> None:
        """Run ``make``, which creates ``target``, unless that would complete a bare git
        repository: put together from the host, no machine's watch may be running to move it
        out."""

        def checked() -> None:
            # One at a time, whichever run it is for: two could each miss the other's part.
            with _MAKING:
                if completes_bare_repo(mount.root, target.rel):
                    raise WorkspaceReadOnlyError(
                        f"{target.path} would make its folder a bare git repository, which the "
                        + "file tools don't make"
                    )
                make()

        await asyncio.to_thread(checked if names_bare_part(target.rel) else make)

    def _file_lock(self, mount: Mount, rel: str) -> AbstractAsyncContextManager[None]:
        """Serialises this backend's reads and writes of one file, so parallel tool calls
        on it can't interleave a rewrite in place."""
        return self._file_locks.holding(mount.root / rel)

    # --- SupportsFilesystem -------------------------------------------------------------

    async def read_bytes(self, path: str) -> bytes:
        if self._virtual_children(self.spell(path)) is not None:
            raise IsADirectoryError(path)
        mount, target = self._host(path)
        async with self._file_lock(mount, target.rel):
            data, _ = await asyncio.to_thread(read_file, mount.root, target.rel)
        return data

    async def write_bytes(self, path: str, data: bytes) -> None:
        if self._virtual_children(self.spell(path)) is not None:
            raise IsADirectoryError(path)
        mount, target = self._writable(path)
        if not target.rel:
            raise IsADirectoryError(path)
        async with self._file_lock(mount, target.rel):
            await self._make(mount, target, partial(write_file, mount.root, target.rel, data))

    async def stat(self, path: str) -> FileEntry:
        normal = self.spell(path)
        if self._virtual_children(normal) is not None:
            return FileEntry(name=posixpath.basename(normal), path=normal, is_dir=True, size=None)
        mount, target = self._host(path)
        info = await asyncio.to_thread(stat_within, mount.root, target.rel)
        is_dir = stat.S_ISDIR(info.st_mode)
        size = info.st_size if stat.S_ISREG(info.st_mode) else None
        name = posixpath.basename(target.path)
        return FileEntry(name=name, path=target.path, is_dir=is_dir, size=size)

    async def list_dir(self, path: str) -> Sequence[FileEntry]:
        normal = self.spell(path)
        children = self._virtual_children(normal)
        if children is not None:
            return [
                FileEntry(name=name, path=f"{normal}/{name}", is_dir=True, size=None)
                for name in children
            ]
        mount, target = self._host(path)
        entries = await asyncio.to_thread(list_within, mount.root, target.rel)
        return [
            FileEntry(
                name=entry.name,
                path=f"{target.path}/{entry.name}",
                is_dir=entry.is_dir,
                size=entry.size,
            )
            for entry in entries
        ]

    async def make_dir(self, path: str) -> None:
        if self._virtual_children(self.spell(path)) is not None:
            return
        mount, target = self._writable(path)
        await self._make(mount, target, partial(make_dirs, mount.root, target.rel))

    async def remove(self, path: str) -> None:
        normal = self.spell(path)
        above_home = normal == "/" or HOME.startswith(normal.rstrip("/") + "/")
        if above_home or self._virtual_children(normal) is not None:
            raise ValueError("cannot remove a folder of the home itself")
        mount, target = self._writable(path)
        if not target.rel:
            raise ValueError(f"cannot remove {target.place.path} itself")
        await asyncio.to_thread(remove_within, mount.root, target.rel)

    async def exists(self, path: str) -> bool:
        if self._virtual_children(self.spell(path)) is not None:
            return True
        try:
            mount, target = self._host(path)
        except ValueError, FileNotFoundError:
            return False
        return await asyncio.to_thread(exists_within, mount.root, target.rel)

    # --- SupportsRealpath ---------------------------------------------------------------

    async def realpath(self, path: str) -> str:
        """The virtual path, normalised. No link is resolved: every operation refuses one,
        so the path names what it acts on. Raises ``PermissionError`` for a path outside
        the home, per the protocol. A folder above the home names itself, so the library can
        refuse to move or copy it."""
        normal = self.spell(path)
        above = HOME.startswith(f"{normal.rstrip('/')}/")
        if above or self._virtual_children(normal) is not None:
            return normal
        try:
            _, target = self._host(path)
        except (ValueError, FileNotFoundError) as exc:
            # A `PermissionError` is what the file tools hand back to the model to correct.
            raise PermissionError(str(exc)) from exc
        return target.path
