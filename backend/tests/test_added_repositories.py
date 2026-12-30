"""Git repositories in a folder the operator added: theirs stay, locked against the agent, and
one the agent makes is still moved out."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import AsyncIterator, Callable, Iterable
from pathlib import Path
from typing import cast, override

import pytest
import smol
from watchfiles._rust_notify import RustNotify

from services.home.backend import Mount
from services.home.git_watch import NestedRepoGuard
from services.home.paths import Place
from services.home.table import RunHome
from services.home.workspace import machine_spec
from services.projects.own_git import OWN_GITS
from services.vm import ConversationMachines, GuestWrites, Platform
from services.vm.guest_writes import Guest
from services.vm.mounts import lock_commands
from services.vm.spec import Bind, MachineSpec
from tests.vm_support import FakeMachine, FakeSmol, install_fake_smol

CODE = Place("projects", "code")


def _repo(folder: Path) -> Path:
    folder.mkdir(parents=True)
    _ = subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    return folder / ".git"


def _spec(root: Path) -> MachineSpec:
    mount = Mount(CODE, root, writable=True, project_id="p", added=True)
    return machine_spec(RunHome(mounts=(mount,), default=CODE, key="c1"), None)


class _SplitGuest(Guest):
    """A machine answering each write watch in it on its own, by the folder it follows."""

    def __init__(self) -> None:
        self._streams: dict[str, asyncio.Queue[str]] = {}

    def lose(self, root: str) -> None:
        self._streams[root].put_nowait(json.dumps({"lost": "too many folders"}) + "\n")

    @override
    async def exec(
        self, command: list[str], opts: smol.ExecOptions | None = None
    ) -> smol.ExecResult:
        if "watch/b-" in command[-1]:
            line = json.dumps({"barrier": int(command[-1].rsplit("b-", 1)[1]), "open": []})
            for stream in self._streams.values():
                stream.put_nowait(line + "\n")
        return smol.ExecResult(exit_code=0, stdout="", stderr="")

    @override
    async def exec_stream(
        self, command: list[str], opts: smol.ExecOptions | None = None
    ) -> AsyncIterator[dict[str, object]]:
        out = self._streams[command[-1]] = asyncio.Queue()
        yield {"kind": "stdout", "data": json.dumps({"ready": True}) + "\n"}
        while True:
            yield {"kind": "stdout", "data": await out.get()}


async def _until(met: Callable[[], object], timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not met():
            await asyncio.sleep(0.02)


async def _watching(tmp_path: Path, root: Path) -> NestedRepoGuard:
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    _ = await guard.prepare("c1", _spec(root))
    guard.watch("c1", [root])
    await guard.ready("c1")
    return guard


async def test_every_repository_there_at_boot_is_locked(tmp_path: Path) -> None:
    root = tmp_path / "code"
    _ = _repo(root)
    _ = _repo(root / "deep" / "app")
    _ = subprocess.run(["git", "init", "-q", "--bare", "mirror"], cwd=root, check=True)
    guard = NestedRepoGuard(tmp_path / "quarantine")
    assert sorted(await guard.prepare("c1", _spec(root))) == [
        f"{CODE.path}/.git",
        f"{CODE.path}/deep/app/.git",
        f"{CODE.path}/mirror",
    ]
    # A lock costs no folder share, of which a machine has few.
    assert len(_spec(root).binds) == 1


async def test_the_operators_repository_survives_their_commit_and_a_move(tmp_path: Path) -> None:
    root = tmp_path / "code"
    git_dir = _repo(root / "app")
    guard = await _watching(tmp_path, root)
    try:
        _ = (git_dir / "index").write_text("changed")
        moved = root / "sorted" / "app"
        moved.parent.mkdir()
        _ = (root / "app").rename(moved)
        # One made after boot shows the watch has seen everything before it.
        fresh = _repo(root / "planted")
        await _until(lambda: not fresh.exists())
        assert (moved / ".git" / "index").read_text() == "changed"
    finally:
        await guard.stop()


async def test_a_repository_put_where_the_operators_was_is_moved_out(tmp_path: Path) -> None:
    root = tmp_path / "code"
    git_dir = _repo(root / "app")
    guard = await _watching(tmp_path, root)
    try:
        _ = (root / "app").rename(root / "old")
        _ = _repo(root / "app")
        await _until(lambda: not git_dir.exists())
        assert (root / "old" / ".git").is_dir()
    finally:
        await guard.stop()


async def test_what_the_watch_missed_is_moved_out_before_the_next_boot(tmp_path: Path) -> None:
    root = tmp_path / "code"
    theirs = _repo(root / "app")
    guard = NestedRepoGuard(tmp_path / "quarantine")
    _ = await guard.prepare("c1", _spec(root))
    planted = _repo(root / "planted")
    await guard.settle("c1", _spec(root))
    assert theirs.is_dir() and not planted.exists()
    assert await guard.prepare("c1", _spec(root)) == [f"{CODE.path}/app/.git"]


async def test_a_linked_git_folder_is_the_operators_and_a_swapped_one_is_not(
    tmp_path: Path,
) -> None:
    root = tmp_path / "code"
    store = _repo(root / "store")
    (root / "app").mkdir()
    link = root / "app" / ".git"
    link.symlink_to(store)
    guard = NestedRepoGuard(tmp_path / "quarantine")
    assert await guard.prepare("c1", _spec(root)) == [f"{CODE.path}/store/.git"]
    await guard.settle("c1", _spec(root))
    assert link.is_symlink()
    link.unlink()
    link.symlink_to(tmp_path)
    await guard.settle("c1", _spec(root))
    assert not link.is_symlink()


async def test_a_kept_repository_is_not_locked(tmp_path: Path) -> None:
    root = tmp_path / "code"
    kept = _repo(root / "mine")
    guard = NestedRepoGuard(tmp_path / "quarantine")
    _ = await guard.keep("c1", kept)
    assert await guard.prepare("c1", _spec(root)) == []
    await guard.settle("c1", _spec(root))
    assert kept.is_dir()


async def test_a_clone_of_the_operators_stays_and_one_of_the_agents_goes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    writes = GuestWrites()
    machines, guard, fake = _guarded_machines(tmp_path, monkeypatch, writes)
    root = tmp_path / "code"
    root.mkdir()
    try:
        async with machines.use("c1", _spec(root), working_dir=CODE.path):
            [machine] = fake.machines
            theirs = _repo(root / "cloned")
            locked = lock_commands([f"{CODE.path}/cloned/.git"])[0]
            await _until(lambda: locked in machine.commands)
            # The agent's, as the machine's watch reports it before the folder is judged.
            machine.report(f"{CODE.path}/made/.git/config")
            made = _repo(root / "made")
            await _until(lambda: not made.exists())
            assert theirs.is_dir()
            # By path, which the agent can re-point, that could unlock the operator's.
            assert not any("umount" in part for c in machine.commands for part in c)
        await machines.release("c1")
        assert theirs.is_dir()
    finally:
        await machines.release_all()
        await guard.stop()


async def test_a_repository_swapped_while_it_is_judged_is_not_the_operators(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    writes = GuestWrites()
    machines, guard, fake = _guarded_machines(tmp_path, monkeypatch, writes)
    root = tmp_path / "code"
    theirs = _repo(root / "app")
    settle = writes.settle

    async def swapping(paths: Iterable[Path] | None = None) -> int:
        if (root / "bait").is_dir() and not (root / "bait").is_symlink():
            fake.machines[-1].report(f"{CODE.path}/moved")
            _ = (root / "bait").rename(root / "moved")
            (root / "bait").symlink_to(root / "app")
        return await settle(paths)

    monkeypatch.setattr(writes, "settle", swapping)
    try:
        async with machines.use("c1", _spec(root), working_dir=CODE.path):
            _ = _repo(root / "bait")
            await _until(lambda: guard.drain("c1") or (root / "moved").exists())
            await _until(lambda: not (root / "moved" / ".git").exists())
            assert theirs.is_dir()
    finally:
        await machines.release_all()
        await guard.stop()


async def test_a_folder_that_cannot_be_watched_costs_the_projects_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, big = tmp_path / "app", tmp_path / "big"
    project.mkdir()
    big.mkdir()

    def limited(paths: list[str], *rest: bool | int) -> RustNotify:
        if str(big) in paths:
            raise OSError("OS file watch limit reached")
        return RustNotify(paths, *cast(tuple[bool, bool, int, bool, bool], rest))

    monkeypatch.setattr("services.home.git_watch.RustNotify", limited)
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    guard.watch("c1", [project], added=[big])
    try:
        async with asyncio.timeout(5):
            await guard.ready("c1")
        planted = _repo(project / "planted")
        await _until(lambda: not planted.exists())
    finally:
        await guard.stop()


async def test_losing_track_of_an_added_folder_leaves_the_projects_known(tmp_path: Path) -> None:
    writes = GuestWrites()
    app, big = tmp_path / "app", tmp_path / "big"
    guest = _SplitGuest()
    binds = [Bind(str(app), "/p/app", False), Bind(str(big), "/p/big", False, added=True)]
    since = writes.seq()
    await writes.watch("c1", guest, binds)
    guest.lose("/p/big")
    await asyncio.sleep(0.05)
    until = await writes.settle([app, big])
    assert writes.wrote(app / "a", since, until, inode=1, replaced=False) is False
    assert writes.wrote(big / "a", since, until, inode=2, replaced=False) is None
    await writes.ending("c1")
    writes.ended("c1", deleted=True)


def _guarded_machines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writes: GuestWrites | None = None
) -> tuple[ConversationMachines, NestedRepoGuard, FakeSmol]:
    fake = install_fake_smol(monkeypatch)
    image = tmp_path / "image"
    _ = image.write_text("")
    platform = Platform.__new__(Platform)
    monkeypatch.setattr(platform, "require", lambda: str(image), raising=False)
    machines = ConversationMachines(
        platform,
        prefix="t",
        cpus=1,
        memory_mb=256,
        idle_ttl_s=60,
        reap_interval_s=60,
        max_machines=2,
        writes=writes,
    )
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    guard.attach(machines)
    return machines, guard, fake


async def test_what_a_machine_plants_as_it_is_deleted_is_moved_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machines, guard, fake = _guarded_machines(tmp_path, monkeypatch)
    root = tmp_path / "code"
    theirs = _repo(root / "app")
    try:
        async with machines.use("c1", _spec(root), working_dir=CODE.path):
            [machine] = fake.machines
        await guard.stop()  # leaves the check at the end on its own
        delete = machine.delete

        async def planting(*_args: object, **_kwargs: object) -> None:
            _ = _repo(root / "planted")
            _ = await delete()

        monkeypatch.setattr(machine, "delete", planting)
        await machines.release("c1")
        assert theirs.is_dir() and not (root / "planted" / ".git").exists()
    finally:
        await machines.release_all()
        await guard.stop()


async def test_a_git_folder_planted_at_the_root_is_never_taken_for_the_operators(
    tmp_path: Path,
) -> None:
    root = tmp_path / "code"
    root.mkdir()
    guard = NestedRepoGuard(tmp_path / "quarantine")
    assert await guard.prepare("c1", _spec(root)) == []
    planted = _repo(root / "x").rename(root / ".git")
    await guard.settle("c1", _spec(root))
    assert not planted.exists()

    # The same after a crash, where only the record of the root is left to tell.
    _ = OWN_GITS.record(root)
    try:
        planted = _repo(root / "y").rename(root / ".git")
        assert await guard.prepare("c1", _spec(root)) == []
        guard.watch("c1", [], added=[root])
        await _until(lambda: not planted.exists())
    finally:
        await guard.stop()
        OWN_GITS.forget(root)


async def test_a_machine_that_outlived_its_delete_is_checked_before_the_next_boot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machines, guard, fake = _guarded_machines(tmp_path, monkeypatch)
    root = tmp_path / "code"
    theirs = _repo(root / "app")
    try:
        async with machines.use("c1", _spec(root), working_dir=CODE.path):
            [first] = fake.machines
        first.delete_error = smol.SmolError("INTERNAL", "still there")
        await machines.release("c1")
        planted = _repo(root / "planted")
        async with machines.use("c1", _spec(root), working_dir=CODE.path):
            assert not planted.exists() and theirs.is_dir()
            [expected] = lock_commands([f"{CODE.path}/app/.git"])
            assert fake.machines[-1].commands[-1] == expected
    finally:
        await machines.release_all()
        await guard.stop()


async def test_a_machine_locks_before_it_runs_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machines, guard, fake = _guarded_machines(tmp_path, monkeypatch)
    root = tmp_path / "code"
    _ = _repo(root / "it's mine")
    try:
        async with machines.use("c1", _spec(root), working_dir=CODE.path):
            [machine] = fake.machines
            assert isinstance(machine, FakeMachine)
            [expected] = lock_commands([f"{CODE.path}/it's mine/.git"])
            assert machine.commands[-1] == expected
            assert guard.watching("c1") == {root.resolve()}
    finally:
        await machines.release_all()
        await guard.stop()


def test_locks_are_split_so_no_command_grows_without_bound() -> None:
    commands = lock_commands([f"/home/agent/projects/code/r{i}/.git" for i in range(250)])
    assert len(commands) == 3
    assert lock_commands([]) == []


def test_a_lock_script_is_valid_shell(tmp_path: Path) -> None:
    [command] = lock_commands([str(tmp_path / "a b" / "it's" / ".git")])
    done = subprocess.run(["sh", "-n", "-c", command[-1]], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
