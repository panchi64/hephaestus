"""The run's workspace: files on the host, commands in the conversation's machine.

The file half is the home's own backend (``backend.py``), so a file tool acts on the real
host folder at once and needs no machine. The command half runs in the conversation's
machine, which mounts the same folders at the same paths, so either half sees what the
other just wrote.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path

from pydantic_ai.workspaces import (
    CommandResult,
    FileEntry,
    WorkspaceCommand,
    WorkspaceRef,
    WorkspaceUnavailableError,
)

from services.projects.repo import admin_dir, agent_made_repository
from services.vm.egress import EgressRules
from services.vm.errors import MachineUnavailableError
from services.vm.machines import ConversationMachines
from services.vm.spec import Bind, Cover, MachineSpec

from .backend import HISTORY, HomeBackend, Mount
from .paths import SESSION, SKILLS
from .table import RunHome
from .transcripts import TRANSCRIPT

#: What a commit in a linked worktree writes in the shared git directory.
_COMMIT_DIRS = ("objects", "refs", "logs")

type HomeResolver = Callable[[], Awaitable[RunHome]]
#: What the run's machine may send out now, or None for no network.
type EgressResolver = Callable[[], Awaitable[EgressRules | None]]


def machine_spec(home: RunHome, allow_hosts: tuple[str, ...] | None) -> MachineSpec:
    """What the conversation's machine mounts and reaches: every place of the home but those
    only the file tools reach, at its path, read-only where the thread may not write it.

    A writable project checkout gets its `.git` bound read-only over it, unless the agent
    made that repository (the backend's git never runs on one). An added folder's
    repositories are locked at boot instead (``git_watch.py``). The session folder's
    `.history`, which the platform writes, is covered: the shell finds only a note that the
    file tools read the transcript. A worktree's git directory is bound read-only at
    its host path, where the worktree's `.git` file points, except what a commit in that
    worktree writes: `objects/`, `refs/`, `logs/` and the worktree's own admin directory.
    `config`, `hooks/` and `info/` stay read-only, because the backend's host git reads
    them during a snapshot or merge, and a filter or hook planted there would run in the
    process holding the key. The host itself exports each read-only bind read-only
    (``services/vm/mounts.py``), but one inside a writable folder holds only against a
    guest without root, which could unmount it. A repository the agent makes elsewhere in
    a shared folder is moved out (``services/home/git_watch.py``).
    """
    binds: list[Bind] = []
    covers: list[Cover] = []
    git_dirs: set[Path] = set()
    for m in home.mounts:
        if m.place in home.host_only:
            continue
        binds.append(Bind(str(m.root), m.place.path, read_only=not m.writable, added=m.added))
        if (
            m.writable
            and not m.added
            and m.place.kind == "projects"
            and (m.root / ".git").is_dir()
            and not agent_made_repository(m.root)
        ):
            binds.append(Bind(str(m.root / ".git"), f"{m.place.path}/.git", read_only=True))
        if m.place == SESSION and m.root.is_dir():
            history = m.root / HISTORY
            history.mkdir(exist_ok=True)
            if history.is_dir() and not history.is_symlink():
                covers.append(Cover(f"{m.place.path}/{HISTORY}", (TRANSCRIPT.name,)))
        if m.git_dir is None:
            continue
        if m.git_dir not in git_dirs:
            git_dirs.add(m.git_dir)
            binds.append(Bind(str(m.git_dir), str(m.git_dir), read_only=True))
        if not m.writable or not m.git_dir.is_dir():
            continue
        for name in _COMMIT_DIRS:
            # A fresh repository may lack `logs/`, and the read-only parent can't grow it.
            (m.git_dir / name).mkdir(exist_ok=True)
        admin = admin_dir(m.git_dir, m.root)
        for part in (*(m.git_dir / name for name in _COMMIT_DIRS), admin):
            if part is not None and part.is_dir() and part not in git_dirs:
                git_dirs.add(part)
                binds.append(Bind(str(part), str(part), read_only=False))
    return MachineSpec(binds=tuple(binds), allow_hosts=allow_hosts, covers=tuple(covers))


class HomeWorkspace:
    """Implements ``WorkspaceBackend``, ``SupportsFilesystem``, ``SupportsRealpath`` and
    ``SupportsCommands``. Building one does no I/O: the home resolves on first use."""

    def __init__(
        self,
        key: str,
        home: HomeResolver,
        egress: EgressResolver,
        machines: ConversationMachines | None,
        skills: Path | None = None,
    ) -> None:
        """``skills`` is the published skills' folder, read without resolving the home, so
        loading a skill at the start of a run doesn't open the thread's worktree."""
        self._ref: WorkspaceRef = WorkspaceRef(provider="hephaestus-home", id=key)
        self._key: str = key
        self._home: HomeResolver = home
        self._egress: EgressResolver = egress
        self._machines: ConversationMachines | None = machines
        self._skills: HomeBackend | None = (
            HomeBackend([Mount(SKILLS, skills, writable=False)], key=key, default=SKILLS)
            if skills is not None
            else None
        )

    @property
    def ref(self) -> WorkspaceRef:
        return self._ref

    async def _reader(self, path: str) -> HomeBackend:
        if self._skills is not None and (path == SKILLS.path or path.startswith(SKILLS.path + "/")):
            return self._skills
        return (await self._home()).backend

    async def working_dir(self) -> str:
        return (await self._home()).default.path

    async def read_bytes(self, path: str) -> bytes:
        return await (await self._reader(path)).read_bytes(path)

    async def write_bytes(self, path: str, data: bytes) -> None:
        await (await self._home()).backend.write_bytes(path, data)

    async def stat(self, path: str) -> FileEntry:
        return await (await self._reader(path)).stat(path)

    async def list_dir(self, path: str) -> Sequence[FileEntry]:
        return await (await self._reader(path)).list_dir(path)

    async def make_dir(self, path: str) -> None:
        await (await self._home()).backend.make_dir(path)

    async def remove(self, path: str) -> None:
        await (await self._home()).backend.remove(path)

    async def exists(self, path: str) -> bool:
        return await (await self._reader(path)).exists(path)

    async def realpath(self, path: str) -> str:
        return await (await self._reader(path)).realpath(path)

    async def run(
        self,
        command: WorkspaceCommand,
        *,
        shell: bool = False,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> CommandResult:
        if self._machines is None:
            raise WorkspaceUnavailableError("commands are unavailable: the VM is disabled")
        home = await self._home()
        rules = await self._egress()
        # Off the event loop: placing a worktree reads files the VM can write.
        spec = await asyncio.to_thread(
            machine_spec, home, rules.allow_hosts if rules is not None else None
        )
        try:
            async with self._machines.use(
                self._key, spec, working_dir=home.default.path, rules=rules
            ) as vm:
                return await vm.run(command, shell=shell, env=env, timeout=timeout)
        except MachineUnavailableError as exc:
            raise WorkspaceUnavailableError(f"commands are unavailable: {exc}") from exc
