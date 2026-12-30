"""A stand-in for the smol SDK, so no test boots a machine."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from pathlib import Path
from typing import final, override

import pytest
import smol

from services.vm.guest_writes import Guest, GuestWrites
from services.vm.image import GuestImage
from services.vm.platform import Platform
from services.vm.spec import Bind


@final
class FakeMachine(smol.AsyncMachine):
    """A machine that records what it is asked and answers every command with success."""

    def __init__(self, config: smol.MachineConfig) -> None:
        super().__init__(smol.Machine.__new__(smol.Machine))
        self.config: smol.MachineConfig = config
        self.deleted: bool = False
        self.commands: list[list[str]] = []
        self.options: list[smol.ExecOptions | None] = []
        self.exit_code: int = 0
        self.written: dict[str, str | bytes] = {}
        self.published: list[int] = []
        self.delete_error: smol.SmolError | None = None
        self.streamed: list[list[str]] = []
        #: What each write watch running in it is yet to say.
        self._watches: list[asyncio.Queue[str]] = []

    def report(self, guest_path: str) -> None:
        """Say a process in the machine wrote ``guest_path``, as its write watch would."""
        self._say({"w": guest_path, "ino": 0})

    def _say(self, line: dict[str, object]) -> None:
        for watch in self._watches:
            watch.put_nowait(json.dumps(line) + "\n")

    @property
    @override
    def id(self) -> str:
        return self.config.name or "unnamed"

    @property
    @override
    def name(self) -> str:
        return self.config.name or "unnamed"

    @override
    async def exec(
        self, command: list[str], opts: smol.ExecOptions | None = None
    ) -> smol.ExecResult:
        self.commands.append(command)
        self.options.append(opts)
        if command[-1].startswith(": > /run/hephaestus/watch/b-"):
            number = int(command[-1].rsplit("b-", 1)[1])
            self._say({"barrier": number, "open": []})
        return smol.ExecResult(exit_code=self.exit_code, stdout="", stderr="")

    @override
    async def exec_stream(
        self, command: list[str], opts: smol.ExecOptions | None = None
    ) -> AsyncIterator[dict[str, object]]:
        """The write watch: ready at once, then each barrier answered in order."""
        self.streamed.append(command)
        lines: asyncio.Queue[str] = asyncio.Queue()
        self._watches.append(lines)
        yield {"kind": "stdout", "data": json.dumps({"ready": True}) + "\n"}
        while True:
            yield {"kind": "stdout", "data": await lines.get()}

    @override
    async def write_file(self, path: str, data: bytes | str, mode: int | None = None) -> None:
        self.written[path] = data

    @override
    async def ports(self) -> list[smol.PublishedPort]:
        return [smol.PublishedPort(guest=g, host=40000 + g) for g in self.published]

    @override
    async def publish(
        self, guest: int, host: int | None = None, protocol: str = "tcp"
    ) -> smol.PublishedPort:
        self.published.append(guest)
        return smol.PublishedPort(guest=guest, host=40000 + guest)

    @override
    async def delete(
        self, include_usage: bool = False, drain_secs: float | None = None
    ) -> smol.MachineUsageReport | None:
        if self.delete_error is not None:
            raise self.delete_error
        self.deleted = True
        return None


@final
class FakeSmol:
    """Patches the SDK's entry points; ``machines`` is every machine created, in order."""

    def __init__(self) -> None:
        self.machines: list[FakeMachine] = []
        self.deleted_names: list[str] = []
        self.create_error: smol.SmolError | None = None
        #: Machines a previous process left behind, as `list` reports them.
        self.leftover: list[str] = []

    async def list(
        self, _conn: smol.ConnectOptions | None = None, _labels: dict[str, str] | None = None
    ) -> list[smol.MachineSummary]:
        live = [m.config.name for m in self.live if m.config.name is not None]
        names = [*self.leftover, *live]
        return [smol.MachineSummary(id=n, name=n, state="running", labels={}) for n in names]

    async def create(
        self, config: smol.MachineConfig | None = None, _conn: smol.ConnectOptions | None = None
    ) -> FakeMachine:
        if self.create_error is not None:
            raise self.create_error
        assert config is not None
        machine = FakeMachine(config)
        self.machines.append(machine)
        return machine

    async def delete_by_name(
        self,
        machine_id: str,
        _conn: smol.ConnectOptions | None = None,
        _drain_secs: float | None = None,
    ) -> None:
        self.deleted_names.append(machine_id)

    @property
    def live(self) -> list[FakeMachine]:
        return [m for m in self.machines if not m.deleted]


def install_fake_smol(monkeypatch: pytest.MonkeyPatch) -> FakeSmol:
    fake = FakeSmol()
    monkeypatch.setattr(smol.AsyncMachine, "create", fake.create)
    monkeypatch.setattr(smol.AsyncMachine, "delete_by_name", fake.delete_by_name)
    monkeypatch.setattr(smol.AsyncMachine, "list", fake.list)
    monkeypatch.setattr(smol, "local_availability", lambda: (True, "", ""))
    return fake


@final
class FakeGuest(Guest):
    """A machine's write watch, scripted: :meth:`wrote` reports a write the way the guest
    watch would, and a barrier is answered after everything reported before it."""

    def __init__(self, *, starts: bool = True, ends: bool = False) -> None:
        self._out: asyncio.Queue[str] = asyncio.Queue()
        #: False for a machine whose watch never reports ready (an image without it).
        self.starts: bool = starts
        #: True for a watch that exits at once (fanotify unavailable, say).
        self.ends: bool = ends
        self.barrier_ok: bool = True
        #: False for agent processes that keep coming back.
        self.kill_ok: bool = True
        self.killed: list[list[str]] = []
        #: Runs before a barrier is answered, as a write racing it would.
        self.before_barrier: list[Callable[[], Awaitable[None]]] = []

    def wrote(self, guest_path: str, inode: int = 0) -> None:
        self.emit(json.dumps({"w": guest_path, "ino": inode}) + "\n")

    def lose_track(self) -> None:
        self.emit(json.dumps({"lost": "the write queue overflowed"}) + "\n")

    def emit(self, piece: str) -> None:
        """Put raw output on the stream, as the guest's pipe hands it over: a piece may
        hold part of a line, or several."""
        self._out.put_nowait(piece)

    @override
    async def exec(
        self, command: list[str], opts: smol.ExecOptions | None = None
    ) -> smol.ExecResult:
        script = command[-1]
        if script.startswith(": > /run/hephaestus/watch/b-") and self.barrier_ok:
            for hook in self.before_barrier:
                await hook()
            number = int(script.rsplit("b-", 1)[1])
            self.emit(json.dumps({"barrier": number, "open": []}) + "\n")
        elif "pkill" in script:
            self.killed.append(command)
            return smol.ExecResult(exit_code=0 if self.kill_ok else 1, stdout="", stderr="")
        return smol.ExecResult(exit_code=0, stdout="", stderr="")

    @override
    async def exec_stream(
        self, command: list[str], opts: smol.ExecOptions | None = None
    ) -> AsyncIterator[dict[str, object]]:
        if self.ends:
            return
        if self.starts:
            yield {"kind": "stdout", "data": json.dumps({"ready": True}) + "\n"}
        while True:
            yield {"kind": "stdout", "data": await self._out.get()}


async def watched(
    writes: GuestWrites, key: str, binds: Iterable[Bind], guest: FakeGuest | None = None
) -> FakeGuest:
    """``guest`` (a new one by default) running as ``key``'s machine, its watch ready."""
    guest = guest or FakeGuest()
    await writes.watch(key, guest, binds)
    return guest


async def ready_platform(tmp_path: Path) -> Platform:
    """A platform whose image exists, brought up through the real bring-up path."""
    image = tmp_path / "image.tar"
    _ = image.write_bytes(b"")
    platform = Platform(GuestImage(tmp_path / "images", override=image))
    await platform.start()
    assert await platform.wait_ready(5.0)
    return platform
