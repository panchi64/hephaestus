"""Concurrent calls on one key take turns, calls on different keys do not: mail transports,
plugin installs, VM machines and standing-file looks."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar, NoReturn, override

import pytest
import smol
from sqlmodel import Session

from core.db import in_session, init_db, make_engine
from core.vault import Vault
from plugins.mail.models import AUTH_PASSWORD, PROVIDER_GMAIL, MailAccount
from plugins.mail.services import connections
from plugins.mail.services.models import AccountSpec
from plugins.mail.services.service import MailService
from services.credential_store import CredentialStore
from services.plugins import PluginRuntime, validate_files
from services.standing_changes import Signature, StandingChanges
from services.vm import ConversationMachines
from services.vm.guest_writes import GuestWrites
from services.vm.spec import Bind, MachineSpec
from tests.mail_fakes import FakeTransport
from tests.test_plugin_runtime import FakeMachine, FakePlatform
from tests.vm_support import FakeMachine as FakeVm
from tests.vm_support import install_fake_smol, ready_platform

#: How long a second caller is given to reach a section it must be kept out of.
OVERLAP_WINDOW_S = 0.5
ARRIVAL_S = 5.0


class Gate:
    """Holds each caller that enters until released."""

    def __init__(self) -> None:
        self.release: asyncio.Event = asyncio.Event()
        self._arrivals: asyncio.Semaphore = asyncio.Semaphore(0)

    async def hold(self) -> None:
        self._arrivals.release()
        _ = await self.release.wait()

    async def arrived(self, within: float = ARRIVAL_S) -> bool:
        """Whether one more caller entered in time."""
        try:
            async with asyncio.timeout(within):
                _ = await self._arrivals.acquire()
        except TimeoutError:
            return False
        return True


class ThreadGate:
    """:class:`Gate` for a section that runs in a worker thread."""

    def __init__(self) -> None:
        self.release: threading.Event = threading.Event()
        self._arrivals: threading.Semaphore = threading.Semaphore(0)

    def hold(self) -> None:
        self._arrivals.release()
        assert self.release.wait(ARRIVAL_S)

    async def arrived(self, within: float = ARRIVAL_S) -> bool:
        return await asyncio.to_thread(self._arrivals.acquire, True, within)


# --- mail transports ------------------------------------------------------------------


class _NoModels:
    async def resolve_background(self, **_kwargs: object) -> NoReturn:
        raise RuntimeError("no utility model configured")


class _Adapter(FakeTransport):
    built: ClassVar[list[_Adapter]] = []
    close_gate: ClassVar[Gate | None] = None

    def __init__(self, spec: AccountSpec) -> None:
        super().__init__()
        self.spec: AccountSpec = spec
        self.closed: bool = False
        _Adapter.built.append(self)

    @override
    async def close(self) -> None:
        if _Adapter.close_gate is not None and self.spec.password == "old":
            await _Adapter.close_gate.hold()
        self.closed = True


async def test_two_calls_after_a_password_edit_build_one_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _Adapter.built = []
    monkeypatch.setattr(_Adapter, "close_gate", None)
    monkeypatch.setattr(connections, "_TRANSPORTS", {PROVIDER_GMAIL: _Adapter})
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    service = MailService(engine, vault, CredentialStore(engine, vault), _NoModels())

    def sealed(password: str) -> str:
        return vault.encrypt_str(f'{{"password": "{password}"}}')

    accounts = [
        MailAccount(
            owner_id="operator",
            name=name,
            address_enc=vault.encrypt_str(f"{name}@example.com"),
            provider=PROVIDER_GMAIL,
            auth_kind=AUTH_PASSWORD,
            secret_enc=sealed("old"),
        )
        for name in ("one", "two")
    ]

    def work(session: Session) -> None:
        session.add_all(accounts)

    await in_session(engine, work)
    one, two = accounts
    _ = await service.connections.open(one)

    def edit(session: Session) -> None:
        stored = session.get(MailAccount, one.id)
        assert stored is not None
        stored.secret_enc = sealed("new")
        session.add(stored)

    await in_session(engine, edit)

    gate = Gate()
    monkeypatch.setattr(_Adapter, "close_gate", gate)
    first = asyncio.create_task(service.connections.open(one))
    second: asyncio.Task[object] | None = None
    try:
        assert await gate.arrived()
        second = asyncio.create_task(service.connections.open(one))
        done, _ = await asyncio.wait({second}, timeout=OVERLAP_WINDOW_S)
        assert not done
        async with asyncio.timeout(ARRIVAL_S):
            _ = await service.connections.open(two)
    finally:
        gate.release.set()
    assert await first is await second
    for_one = [a for a in _Adapter.built if a.spec.account_id == one.id]
    assert len(for_one) == 2
    assert [a.closed for a in for_one] == [True, False]


# --- plugin installs ------------------------------------------------------------------


class _SlowInstall(FakeMachine):
    def __init__(self, config: smol.MachineConfig, gate: Gate) -> None:
        super().__init__(config, lambda _: smol.ExecResult(0, '{"ok": true}', ""))
        self._gate: Gate = gate

    @override
    async def exec(
        self, command: list[str], opts: smol.ExecOptions | None = None
    ) -> smol.ExecResult:
        if command[0] == "sh":
            await self._gate.hold()
        return await super().exec(command, opts)


def _plugin_call(runtime: PluginRuntime, code: str) -> Callable[[], asyncio.Task[object]]:
    manifest_text = (
        "name: probe\ndescription: A probe.\ntools:\n"
        + "  - {name: echo, description: Echo, entry: probe:echo}\n"
    )
    files = {"plugin.yaml": manifest_text.encode(), "probe.py": code.encode()}
    manifest = validate_files(files)
    tool = manifest.tool("echo")
    assert tool is not None

    def start() -> asyncio.Task[object]:
        return asyncio.create_task(
            runtime.call(manifest, files, tool, {}, hosts=[], secret_values={})
        )

    return start


async def test_a_version_installs_once_however_many_calls_arrive_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    gate = Gate()
    made: list[_SlowInstall] = []

    async def create(config: smol.MachineConfig, _options: smol.ConnectOptions) -> _SlowInstall:
        made.append(_SlowInstall(config, gate))
        return made[-1]

    monkeypatch.setattr(smol.AsyncMachine, "create", create)
    runtime = PluginRuntime(FakePlatform(tmp_path), tmp_path / "installed", prefix="heph-test")
    call = _plugin_call(runtime, "def echo(): return 1\n")
    other = _plugin_call(runtime, "def echo(): return 2\n")

    tasks = [call()]
    try:
        assert await gate.arrived()
        tasks.append(call())
        assert not await gate.arrived(OVERLAP_WINDOW_S)
        tasks.append(other())
        assert await gate.arrived()
    finally:
        gate.release.set()
    _ = await asyncio.gather(*tasks)
    installs = [m for m in made if not m.mounts[0].read_only]
    assert len(installs) == 2


# --- VM machines ----------------------------------------------------------------------


async def test_two_uses_of_one_conversation_boot_one_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fake = install_fake_smol(monkeypatch)
    gate = Gate()

    async def create(config: smol.MachineConfig, _conn: smol.ConnectOptions) -> FakeVm:
        await gate.hold()
        return await fake.create(config)

    monkeypatch.setattr(smol.AsyncMachine, "create", create)
    pool = ConversationMachines(
        await ready_platform(tmp_path),
        prefix="heph-test",
        cpus=1,
        memory_mb=256,
        idle_ttl_s=3600.0,
        reap_interval_s=3600.0,
        max_machines=4,
    )
    spec = MachineSpec(binds=(Bind("/host/a", "/home/agent/session", False),), allow_hosts=None)

    async def use(key: str) -> None:
        async with pool.use(key, spec, working_dir="/home/agent"):
            pass

    tasks = [asyncio.create_task(use("conv-1"))]
    try:
        assert await gate.arrived()
        tasks.append(asyncio.create_task(use("conv-1")))
        assert not await gate.arrived(OVERLAP_WINDOW_S)
        tasks.append(asyncio.create_task(use("conv-2")))
        assert await gate.arrived()
    finally:
        gate.release.set()
    _ = await asyncio.gather(*tasks)
    assert len(fake.machines) == 2
    await pool.release_all()


# --- standing files -------------------------------------------------------------------


class _AgentWroteEverything(GuestWrites):
    @override
    def wrote(
        self, host: Path, since: int, until: int, *, inode: int, replaced: bool
    ) -> bool | None:
        return True


async def test_a_slow_look_cannot_leave_an_older_baseline_behind(tmp_path: Path):
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    changes = StandingChanges(engine, _AgentWroteEverything())
    path = tmp_path / "MEMORY.md"
    old: Signature = (1, 1, 1, 1)
    new: Signature = (2, 2, 2, 2)
    gate = ThreadGate()

    def read_new() -> tuple[None, dict[Path, Signature]]:
        return None, {path: new}

    def read_old_slowly() -> tuple[None, dict[Path, Signature]]:
        gate.hold()
        return None, {path: old}

    _ = await changes.look("ws", lambda: (None, {path: old}))
    slow = asyncio.create_task(changes.look("ws", read_old_slowly))
    quick: asyncio.Task[tuple[None, list[Path]]] | None = None
    try:
        assert await gate.arrived()
        quick = asyncio.create_task(changes.look("ws", read_new))
        done, _ = await asyncio.wait({quick}, timeout=OVERLAP_WINDOW_S)
        assert not done
        async with asyncio.timeout(ARRIVAL_S):
            _ = await changes.look("other", read_new)
    finally:
        gate.release.set()
    _ = await slow
    _ = await quick
    _, changed = await changes.look("ws", read_new)
    assert changed == []
