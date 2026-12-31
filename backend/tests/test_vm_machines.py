"""One machine per conversation: when it is created, reused, restarted, reaped and purged,
and the spec, allowlist and address range a machine is given."""

from __future__ import annotations

import asyncio
import ipaddress
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
import smol
from pydantic_ai.workspaces import CommandResult, WorkspaceCommand
from pydantic_ai_harness.smol_sandbox import SmolSandboxBackend

from core.container import ServiceContainer
from runs import Run, RunStream
from services.egress import EgressPolicy
from services.home.backend import Mount
from services.home.paths import (
    AGENTS,
    DRAFTS,
    MEMORY,
    PLUGINS,
    ROUTINES,
    SESSION,
    SESSIONS,
    SKILLS,
    Place,
)
from services.home.table import RunHome
from services.home.workspace import machine_spec
from services.offline import OfflineModeService
from services.projects.own_git import OWN_GITS
from services.vm import (
    ConversationMachines,
    GuestImage,
    GuestWrites,
    MachineUnavailableError,
    Platform,
)
from services.vm import machines as machines_module
from services.vm import mounts as mounts_module
from services.vm.egress import EgressGate, UploadGrants
from services.vm.guest import AgentBackend, GuestOwner, account_setup, as_agent
from services.vm.mounts import (
    CMDLINE_MAX,
    MAX_SHARES_OFFLINE,
    MAX_SHARES_ONLINE,
    STAGING,
    Share,
    plan,
)
from services.vm.services import public_cidrs
from services.vm.spec import Bind, Cover, MachineSpec
from tools import RunDeps
from tools.home_workspace import allowed_hosts

from .vm_support import FakeMachine, FakeSmol, install_fake_smol, ready_platform

SPEC_A = MachineSpec(binds=(Bind("/host/a", "/home/agent/session", False),), allow_hosts=None)
SPEC_B = MachineSpec(
    binds=(Bind("/host/a", "/home/agent/session", False),), allow_hosts=("pypi.org",)
)


@pytest.fixture
def on_aarch64(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mounts_module, "MAX_SHARES_OFFLINE", 18)
    monkeypatch.setattr(mounts_module, "MAX_SHARES_ONLINE", 10)


def test_every_share_is_live_never_a_staged_copy():
    binds = (Bind("/host/p", "/home/agent/projects/p", False), Bind("/host/r", "/r", True))
    mounts = plan(binds).mounts()
    assert [m.target for m in mounts] == [f"{STAGING}/0", f"{STAGING}/1"]
    assert [(m.source, m.read_only) for m in mounts] == [("/host/p", False), ("/host/r", True)]
    assert not any(m.staged for m in mounts)


class TestTheShareLayout:
    """Binds reach the guest as few shares as expose nothing more (``services/vm/mounts``)."""

    def test_a_nested_bind_rides_the_share_of_its_mode_that_holds_it(self, tmp_path: Path):
        project = tmp_path / "app"
        (project / ".git").mkdir(parents=True)
        layout = plan(
            (
                Bind(str(project), "/home/agent/projects/app", True),
                Bind(str(project / ".git"), str(project / ".git"), True),
            )
        )
        assert layout.shares == (Share(str(project), True),)
        assert [p.staged for p in layout.placed] == [f"{STAGING}/0", f"{STAGING}/0/.git"]

    def test_a_read_only_hole_in_a_writable_folder_is_its_own_read_only_share(self, tmp_path: Path):
        project = tmp_path / "app"
        (project / ".git").mkdir(parents=True)
        layout = plan(
            (
                Bind(str(project), "/home/agent/projects/app", False),
                Bind(str(project / ".git"), "/home/agent/projects/app/.git", True),
            )
        )
        assert layout.shares == (Share(str(project), False), Share(str(project / ".git"), True))

    def test_a_writable_bind_never_rides_a_read_only_share(self, tmp_path: Path):
        git_dir = tmp_path / "repo" / ".git"
        (git_dir / "objects").mkdir(parents=True)
        layout = plan(
            (
                Bind(str(git_dir), str(git_dir), True),
                Bind(str(git_dir / "objects"), str(git_dir / "objects"), False),
            )
        )
        assert layout.shares == (Share(str(git_dir), True), Share(str(git_dir / "objects"), False))

    def test_a_bind_reached_through_a_link_gets_its_own_share(self, tmp_path: Path):
        project, elsewhere = tmp_path / "app", tmp_path / "elsewhere"
        project.mkdir()
        elsewhere.mkdir()
        (project / ".git").symlink_to(elsewhere)
        layout = plan(
            (
                Bind(str(project), "/p", False),
                Bind(str(project / ".git"), "/p/.git", True),
            )
        )
        assert len(layout.shares) == 2

    def test_read_only_folders_that_fill_their_parent_share_it(self, tmp_path: Path):
        library = tmp_path / "library"
        names = ("skills", "agents", "plugins", "routines")
        for name in names:
            (library / name).mkdir(parents=True)
        binds = tuple(Bind(str(library / n), f"/home/agent/{n}", True) for n in names)

        assert plan(binds).shares == (Share(str(library), True),)

        # Anything else in the parent would be exposed with them, so they stay apart.
        (library / "keys").mkdir()
        assert len(plan(binds).shares) == len(names)

    def test_the_script_binds_outer_folders_first_and_closes_the_staging(self):
        layout = plan(
            (
                Bind("/host/p/.git", "/home/agent/projects/p/.git", True),
                Bind("/host/p", "/home/agent/projects/p", False),
            )
        )
        script = layout.script()[-1].splitlines()
        assert script[1] == f"chmod 700 {STAGING}"
        binds = [line for line in script if line.startswith("bind ")]
        assert binds == [
            f"bind {STAGING}/0 /home/agent/projects/p rw",
            f"bind {STAGING}/1 /home/agent/projects/p/.git ro",
        ]

    @pytest.mark.usefixtures("on_aarch64")
    def test_a_worktree_thread_fits_a_networked_machine_whatever_its_sub_agents(
        self, tmp_path: Path
    ):
        for children in (0, 1, 2, 5):
            home = _thread_home(tmp_path / str(children), children)
            layout = plan(machine_spec(home, None).binds)
            assert len(layout.shares) == 10
            layout.check(online=True, name="n" * 63)

    def test_a_worktree_thread_is_refused_where_the_host_has_too_few_interrupt_lines(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        # x86_64: a boot past the cap fails after the thread's running machine has been ended.
        monkeypatch.setattr(mounts_module, "MAX_SHARES_ONLINE", 7)
        layout = plan(machine_spec(_thread_home(tmp_path, 0), None).binds)
        with pytest.raises(MachineUnavailableError, match="holds at most 7"):
            layout.check(online=True, name="n" * 63)

    def test_a_project_costs_one_share_and_one_for_the_operators_git(self, tmp_path: Path):
        for made_by_agent, shares in ((False, 6), (True, 5)):
            root = tmp_path / str(made_by_agent)
            home = _project_home(root)
            project = root / "project"
            # As the git watch records the folder when the machine mounts it.
            if made_by_agent:
                (project / ".git").rmdir()
                _ = OWN_GITS.record(project)
                (project / ".git").mkdir()
            try:
                assert len(plan(machine_spec(home, None).binds).shares) == shares
            finally:
                OWN_GITS.forget(project)

    def test_each_further_project_it_may_write_costs_two(self, tmp_path: Path):
        home = _thread_home(tmp_path, 0, leased=1)
        assert len(plan(machine_spec(home, None).binds).shares) == 12

    def test_the_transcript_is_covered_not_shared(self, tmp_path: Path):
        spec = machine_spec(_project_home(tmp_path), None)
        assert spec.covers == (Cover("/home/agent/session/.history", ("transcript.md",)),)
        assert not any(".history" in b.target for b in spec.binds)
        assert not any(b.target == "/home/agent/sessions" for b in spec.binds)
        script = plan(spec.binds, spec.covers).script()[-1]
        cover = "/home/agent/session/.history"
        assert f"tmpfs {cover}" in script and script.rstrip().endswith(f"ro {cover}")
        assert f"> {cover}/transcript.md" in script

    def test_the_line_estimate_covers_a_measured_boot(self):
        """Measured offline with one share at `/mnt/xyz`: 683 bytes, for an 18-character
        machine name and an 11-character DNS server."""
        layout = plan((Bind("/h", "/mnt/xyz", True),))
        assert layout.line_length(online=False, name="n" * 18) >= 683

    def test_the_command_line_fits_at_either_share_cap(self):
        for online, cap in ((False, MAX_SHARES_OFFLINE), (True, MAX_SHARES_ONLINE)):
            layout = plan(tuple(Bind(f"/h/{i}", f"/t/{i}", False) for i in range(cap)))
            assert layout.line_length(online=online, name="n" * 63) < CMDLINE_MAX
            layout.check(online=online, name="n" * 63)


def _thread_home(root: Path, children: int, leased: int = 0) -> RunHome:
    """A worktree thread's home as ``tools/home.py`` builds it, with ``children`` sub-agent
    worktrees at the length ``services/projects/fork.py`` names them, and ``leased`` more
    projects with a repository that it holds write leases on."""
    project = root / "project"
    git_dir = project / ".git"
    for name in ("objects", "refs", "logs"):
        (git_dir / name).mkdir(parents=True)
    trees = [
        (f"wt-{i}", root / "worktrees" / f"{'p' * 32}-{'c' * 32}-s-{i:08x}")
        for i in range(children)
    ]
    trees.insert(0, ("app", root / "worktrees" / f"{'p' * 32}-{'c' * 32}"))
    mounts = [*_shared(root), Mount(Place("projects", "app"), project, False)]
    for name, tree in trees:
        tree.mkdir(parents=True)
        admin = git_dir / "worktrees" / tree.name
        admin.mkdir(parents=True)
        _ = (admin / "gitdir").write_text(str(tree / ".git"))
        mounts.append(Mount(Place("worktrees", name), tree, True, git_dir=git_dir))
    for i in range(leased):
        other = root / f"lib-{i}"
        (other / ".git").mkdir(parents=True)
        mounts.append(Mount(Place("projects", f"lib-{i}"), other, True))
    host_only = frozenset({SESSIONS, *(Place("worktrees", name) for name, _ in trees[1:])})
    return RunHome(mounts=tuple(mounts), default=SESSION, key="t", host_only=host_only)


def _shared(root: Path) -> list[Mount]:
    """The folders every thread holds, laid out as on the host."""
    volume = root / "volume"
    library = volume / "library"
    for name in ("skills", "agents", "plugins", "routines"):
        (library / name).mkdir(parents=True)
    sessions = volume / "sandbox" / "work"
    for folder in (volume / "memory", volume / "drafts", volume / "browser", sessions / "s"):
        folder.mkdir(parents=True)
    return [
        Mount(SESSION, sessions / "s", True),
        Mount(SESSIONS, sessions, False),
        Mount(MEMORY, volume / "memory", True),
        *(Mount(p, library / p.kind, False) for p in (SKILLS, AGENTS, PLUGINS, ROUTINES)),
        Mount(DRAFTS, volume / "drafts", True),
    ]


def _project_home(root: Path) -> RunHome:
    """A thread started in a project with the operator's repository, which it may write."""
    project = root / "project"
    (project / ".git").mkdir(parents=True)
    mounts = (*_shared(root), Mount(Place("projects", "app"), project, True))
    return RunHome(mounts=mounts, default=SESSION, key="t", host_only=frozenset({SESSIONS}))


class TestThePreflight:
    async def test_a_home_past_the_networked_cap_is_refused_in_plain_words(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        spec = machine_spec(_thread_home(tmp_path / "h", 0, leased=1), ("pypi.org",))

        with pytest.raises(MachineUnavailableError, match="too many folders to mount"):
            await _touch_use(pool, "conv-1", spec)

        assert fake.machines == []

    @pytest.mark.usefixtures("on_aarch64")
    async def test_the_same_home_boots_offline(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        spec = machine_spec(_thread_home(tmp_path / "h", 2, leased=4), None)

        await _touch_use(pool, "conv-1", spec)

        assert len(fake.machines[0].config.mounts or []) == 18

    async def test_a_refused_restart_keeps_the_running_machine(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        await _touch_use(pool, "conv-1", SPEC_B)
        spec = machine_spec(_thread_home(tmp_path / "h", 0, leased=1), ("pypi.org",))

        with pytest.raises(MachineUnavailableError, match="too many folders"):
            await _touch_use(pool, "conv-1", spec)

        assert pool.running("conv-1") and not fake.machines[0].deleted

    async def test_a_failed_bind_deletes_the_machine_and_says_so(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        real_exec = FakeMachine.exec

        async def failing_binds(
            self: FakeMachine, command: list[str], opts: smol.ExecOptions | None = None
        ) -> smol.ExecResult:
            if command[-1].startswith("set -eu"):
                return smol.ExecResult(
                    exit_code=1, stdout="", stderr="/p is reached through a link"
                )
            return await real_exec(self, command, opts)

        monkeypatch.setattr(FakeMachine, "exec", failing_binds)

        with pytest.raises(MachineUnavailableError, match="could not mount.*through a link"):
            await _touch_use(pool, "conv-1")

        assert fake.machines[0].deleted and not pool.running("conv-1")


async def _pool(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    idle_ttl_s: float = 3600.0,
    max_machines: int = 4,
) -> tuple[ConversationMachines, FakeSmol]:
    fake = install_fake_smol(monkeypatch)
    pool = ConversationMachines(
        await ready_platform(tmp_path),
        prefix="heph-test",
        cpus=1,
        memory_mb=256,
        idle_ttl_s=idle_ttl_s,
        reap_interval_s=3600.0,
        max_machines=max_machines,
    )
    return pool, fake


class TestTheWriteWatch:
    """Each machine runs the write watch from boot to delete (``services/vm/guest_writes``)."""

    async def _watched_pool(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[ConversationMachines, FakeSmol, GuestWrites]:
        fake = install_fake_smol(monkeypatch)
        writes = GuestWrites()
        pool = ConversationMachines(
            await ready_platform(tmp_path),
            prefix="heph-test",
            cpus=1,
            memory_mb=256,
            idle_ttl_s=3600.0,
            reap_interval_s=3600.0,
            max_machines=4,
            writes=writes,
        )
        return pool, fake, writes

    async def test_the_watch_runs_as_root_before_any_command(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake, _ = await self._watched_pool(tmp_path, monkeypatch)
        async with pool.use("conv-1", SPEC_A, working_dir="/home/agent/session"):
            machine = fake.machines[0]
            # Watching before the machine is handed out, so no command of the agent's
            # runs unwatched.
            assert machine.streamed == [
                ["python3", "/opt/hephaestus/write_watch.py", "/home/agent/session"]
            ]
            watching = machine.options[-1]
            assert watching is not None and watching.user == "0"
        await pool.release_all()

    async def test_the_agents_processes_stop_before_the_last_report_and_the_delete(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake, writes = await self._watched_pool(tmp_path, monkeypatch)
        await _touch_use(pool, "conv-1")
        await pool.release("conv-1")

        machine = fake.machines[0]
        kill = next(i for i, c in enumerate(machine.commands) if "pkill -KILL -u agent" in c[-1])
        barrier = next(
            i for i, c in enumerate(machine.commands) if "/run/hephaestus/watch/b-" in c[-1]
        )
        assert kill < barrier and machine.deleted
        start = await writes.settle()
        after = await writes.settle()
        assert writes.wrote(Path("/host/a/f"), start, after, inode=0, replaced=True) is False

    async def test_a_machine_that_outlived_its_delete_makes_its_folders_unknown(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake, writes = await self._watched_pool(tmp_path, monkeypatch)
        await _touch_use(pool, "conv-1")
        fake.machines[0].delete_error = smol.SmolError("INTERNAL", "busy")

        await pool.release("conv-1")

        start = await writes.settle()
        after = await writes.settle()
        assert writes.wrote(Path("/host/a/f"), start, after, inode=0, replaced=False) is None


async def _touch_use(pool: ConversationMachines, key: str, spec: MachineSpec = SPEC_A) -> None:
    async with pool.use(key, spec, working_dir="/home/agent/session"):
        pass


class TestCreateAndReuse:
    async def test_a_machine_is_created_once_and_reused_for_the_same_spec(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)

        await _touch_use(pool, "conv-1")
        await _touch_use(pool, "conv-1")

        assert len(fake.machines) == 1
        assert pool.running("conv-1")
        assert pool.machine("conv-1") is fake.machines[0]

    async def test_a_machine_boots_with_the_specs_mounts_and_allowlist(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)

        await _touch_use(pool, "Conv_1", SPEC_B)

        config = fake.machines[0].config
        assert config.name == "heph-test-c-conv-1"
        assert config.mounts is not None
        [mount] = config.mounts
        assert (mount.source, mount.target, mount.read_only) == ("/host/a", f"{STAGING}/0", False)
        assert config.resources is not None
        assert config.resources.allow_hosts == ["pypi.org"]
        assert "heph-test-c-conv-1" in fake.deleted_names
        machine = fake.machines[0]
        line = f"bind {STAGING}/0 /home/agent/session rw"
        [at] = [i for i, c in enumerate(machine.commands) if c[-1].endswith(line)]
        opts = machine.options[at]
        assert opts is not None and opts.user == "0"

    async def test_no_allowlist_means_no_network_rule_is_set(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)

        await _touch_use(pool, "conv-1", SPEC_A)

        config = fake.machines[0].config
        assert config.resources is not None
        assert not config.resources.allow_hosts

    async def test_each_conversation_has_its_own_machine(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)

        await _touch_use(pool, "a")
        await _touch_use(pool, "b")

        assert len(fake.machines) == 2
        assert pool.machine("a") is not pool.machine("b")

    async def test_a_backend_is_kept_per_working_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch)

        async with pool.use("c", SPEC_A, working_dir="/home/agent/session") as first:
            pass
        async with pool.use("c", SPEC_A, working_dir="/home/agent/session") as again:
            pass
        async with pool.use("c", SPEC_A, working_dir="/home/agent/projects/x") as other:
            pass

        assert again is first
        assert other is not first

    async def test_a_machine_that_will_not_start_is_reported_and_not_kept(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        fake.create_error = smol.SmolError("INTERNAL", "no memory")

        with pytest.raises(MachineUnavailableError, match="did not start"):
            await _touch_use(pool, "conv-1")

        assert not pool.running("conv-1")

    async def test_a_new_machine_first_makes_the_agent_account_as_root(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        fake = install_fake_smol(monkeypatch)
        pool = ConversationMachines(
            await ready_platform(tmp_path),
            prefix="heph-test",
            cpus=1,
            memory_mb=256,
            idle_ttl_s=60.0,
            reap_interval_s=60.0,
            max_machines=2,
            owner=GuestOwner(uid=501, gid=20),
        )

        await _touch_use(pool, "conv-1")

        (machine,) = fake.machines
        assert machine.commands[0] == account_setup(GuestOwner(uid=501, gid=20))
        assert "useradd -o -u 501 -g 20" in machine.commands[0][-1]
        opts = machine.options[0]
        assert opts is not None and opts.user == "0"
        environment = machine.config.env
        assert environment is not None
        assert not any("/home/agent" in value for value in environment.values())

    async def test_a_machine_whose_account_fails_is_deleted_and_reported(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        real_create = fake.create

        async def failing_create(
            config: smol.MachineConfig | None = None, _conn: smol.ConnectOptions | None = None
        ) -> FakeMachine:
            machine = await real_create(config, _conn)
            machine.exit_code = 9
            return machine

        monkeypatch.setattr(smol.AsyncMachine, "create", failing_create)

        with pytest.raises(MachineUnavailableError, match="agent account"):
            await _touch_use(pool, "conv-1")

        assert fake.machines[0].deleted
        assert not pool.running("conv-1")

    async def test_nothing_boots_while_the_platform_is_unavailable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        fake = install_fake_smol(monkeypatch)
        platform = Platform(GuestImage(tmp_path / "images"), enabled=False)
        await platform.start()
        pool = ConversationMachines(
            platform,
            prefix="heph-test",
            cpus=1,
            memory_mb=256,
            idle_ttl_s=60.0,
            reap_interval_s=60.0,
            max_machines=2,
        )

        with pytest.raises(MachineUnavailableError, match="disabled"):
            await _touch_use(pool, "conv-1")

        assert fake.machines == []


SPEC_C = MachineSpec(binds=SPEC_B.binds, allow_hosts=("example.com", "pypi.org"))


async def _gated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, live: bool = True
) -> tuple[ConversationMachines, FakeSmol, EgressGate, list[tuple[str, tuple[str, ...]]]]:
    fake = install_fake_smol(monkeypatch)
    gate = EgressGate(UploadGrants())
    updates: list[tuple[str, tuple[str, ...]]] = []

    async def set_allowlist(name: str, hosts: tuple[str, ...]) -> bool:
        updates.append((name, hosts))
        return live

    monkeypatch.setattr(machines_module, "set_allowlist", set_allowlist)
    pool = ConversationMachines(
        await ready_platform(tmp_path),
        prefix="heph-test",
        cpus=1,
        memory_mb=256,
        idle_ttl_s=3600.0,
        reap_interval_s=3600.0,
        max_machines=4,
        gate=gate,
    )
    return pool, fake, gate, updates


class TestEgress:
    async def test_a_networked_machine_boots_bound_to_the_gate_and_trusting_its_ca(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake, gate, _ = await _gated(tmp_path, monkeypatch)

        await _touch_use(pool, "conv-1", SPEC_B)

        (machine,) = fake.machines
        binding = machine.config.egress_interceptor
        assert binding is not None and binding.address.startswith("127.0.0.1:")
        [account] = [c for c in machine.commands if "useradd" in c[-1]]
        assert gate.ca_pem.strip().splitlines()[1] in account[-1]
        await pool.stop()
        await gate.stop()

    async def test_a_machine_without_network_has_no_gate(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake, gate, _ = await _gated(tmp_path, monkeypatch)

        await _touch_use(pool, "conv-1", SPEC_A)

        assert fake.machines[0].config.egress_interceptor is None
        assert not any("ca-certificates" in c[-1] for c in fake.machines[0].commands)
        await gate.stop()

    async def test_a_changed_allowlist_reaches_the_running_machine(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake, gate, updates = await _gated(tmp_path, monkeypatch)
        await _touch_use(pool, "conv-1", SPEC_B)

        await _touch_use(pool, "conv-1", SPEC_C)

        assert len(fake.machines) == 1 and not fake.machines[0].deleted
        assert updates == [("heph-test-c-conv-1", ("example.com", "pypi.org"))]
        await _touch_use(pool, "conv-1", SPEC_C)
        assert len(updates) == 1
        await gate.stop()

    async def test_an_allowlist_the_machine_refuses_live_restarts_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake, gate, _ = await _gated(tmp_path, monkeypatch, live=False)
        await _touch_use(pool, "conv-1", SPEC_B)

        await _touch_use(pool, "conv-1", SPEC_C)

        assert len(fake.machines) == 2 and fake.machines[0].deleted
        await gate.stop()

    async def test_going_online_restarts_the_machine(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake, gate, updates = await _gated(tmp_path, monkeypatch)
        await _touch_use(pool, "conv-1", SPEC_A)

        await _touch_use(pool, "conv-1", SPEC_B)

        assert len(fake.machines) == 2 and updates == []
        await gate.stop()


class TestRestart:
    async def test_a_changed_spec_replaces_the_machine(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        await _touch_use(pool, "conv-1", SPEC_A)

        await _touch_use(pool, "conv-1", SPEC_B)

        assert len(fake.machines) == 2
        assert fake.machines[0].deleted and not fake.machines[1].deleted
        assert pool.machine("conv-1") is fake.machines[1]

    async def test_a_restart_waits_for_the_command_in_flight(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        entered = asyncio.Event()
        leave = asyncio.Event()

        async def hold() -> None:
            async with pool.use("conv-1", SPEC_A, working_dir="/home/agent/session"):
                entered.set()
                _ = await leave.wait()

        holder = asyncio.create_task(hold())
        _ = await entered.wait()
        restart = asyncio.create_task(_touch_use(pool, "conv-1", SPEC_B))
        for _ in range(5):
            await asyncio.sleep(0)

        assert not restart.done()
        assert not fake.machines[0].deleted

        leave.set()
        _ = await asyncio.gather(holder, restart)

        assert fake.machines[0].deleted
        assert len(fake.machines) == 2

    async def test_a_restart_behind_a_long_command_is_refused_rather_than_held(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        monkeypatch.setattr(machines_module, "_RESTART_WAIT_S", 0.01)
        entered = asyncio.Event()
        leave = asyncio.Event()

        async def hold() -> None:
            async with pool.use("conv-1", SPEC_A, working_dir="/home/agent/session"):
                entered.set()
                _ = await leave.wait()

        holder = asyncio.create_task(hold())
        _ = await entered.wait()

        with pytest.raises(MachineUnavailableError, match="still running"):
            await _touch_use(pool, "conv-1", SPEC_B)

        leave.set()
        await holder
        assert not fake.machines[0].deleted


class TestReaping:
    async def test_a_sweep_reaps_idle_machines_and_leaves_busy_ones(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch, idle_ttl_s=0.0)
        await _touch_use(pool, "idle")

        async with pool.use("busy", SPEC_A, working_dir="/home/agent/session"):
            await pool.sweep()
            assert not pool.running("idle")
            assert pool.running("busy")

        assert fake.machines[0].deleted
        assert not fake.machines[1].deleted

    async def test_a_sweep_keeps_a_machine_used_within_the_ttl(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch, idle_ttl_s=3600.0)
        await _touch_use(pool, "conv-1")

        await pool.sweep()

        assert pool.running("conv-1")

    async def test_release_deletes_the_machine_and_a_later_use_makes_another(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        await _touch_use(pool, "conv-1")

        await pool.release("conv-1")
        await pool.release("never-had-one")
        await _touch_use(pool, "conv-1")

        assert fake.machines[0].deleted
        assert len(fake.machines) == 2

    async def test_stop_deletes_every_machine(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        await _touch_use(pool, "a")
        await _touch_use(pool, "b")

        await pool.stop()

        assert all(m.deleted for m in fake.machines)
        assert not pool.running("a") and not pool.running("b")


class TestTheCap:
    async def test_the_least_recently_used_idle_machine_makes_room(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch, max_machines=2)
        await _touch_use(pool, "old")
        await _touch_use(pool, "newer")
        pool.touch("old")

        await _touch_use(pool, "third")

        assert not pool.running("newer")
        assert pool.running("old") and pool.running("third")
        assert fake.machines[1].deleted

    async def test_a_kept_machine_is_still_evicted_by_when_it_was_last_used(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch, max_machines=2)
        await _touch_use(pool, "watched")
        await _touch_use(pool, "newer")
        pool.keep("watched", 60.0)

        await _touch_use(pool, "third")

        assert not pool.running("watched")
        assert pool.running("newer")

    async def test_the_reaper_leaves_a_kept_machine_until_the_hold_lapses(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        now = [1000.0]
        monkeypatch.setattr("services.vm.machines.time.monotonic", lambda: now[0])
        pool, _ = await _pool(tmp_path, monkeypatch, idle_ttl_s=0.0)
        await _touch_use(pool, "watched")
        pool.keep("watched", 30.0)

        await pool.sweep()
        assert pool.running("watched")

        now[0] += 30.0
        await pool.sweep()
        assert not pool.running("watched")

    async def test_when_every_machine_is_busy_a_new_conversation_is_refused(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch, max_machines=1)

        async with pool.use("busy", SPEC_A, working_dir="/home/agent/session"):
            with pytest.raises(MachineUnavailableError, match="busy"):
                await _touch_use(pool, "other")

        assert pool.running("busy") and not pool.running("other")

    async def test_a_busy_machine_is_never_the_one_evicted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch, max_machines=2)
        await _touch_use(pool, "idle")

        async with pool.use("busy", SPEC_A, working_dir="/home/agent/session"):
            await _touch_use(pool, "third")
            assert pool.running("busy") and pool.running("third")
            assert not pool.running("idle")


class TestPurge:
    async def test_it_removes_the_conversation_and_its_delegates_only(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch)
        for key in ("c1", "c1/agent", "c1/agent/deeper", "c10", "c2"):
            await _touch_use(pool, key)

        await pool.purge("c1")

        assert not pool.running("c1")
        assert not pool.running("c1/agent")
        assert not pool.running("c1/agent/deeper")
        assert pool.running("c10") and pool.running("c2")


class TestOrphans:
    async def test_start_deletes_conversation_machines_a_dead_process_left(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        fake.leftover = ["heph-test-c-old-conv", "heph-test-services", "heph-other-c-x"]

        await pool.start()
        await pool.stop()

        assert "heph-test-c-old-conv" in fake.deleted_names
        assert "heph-test-services" not in fake.deleted_names
        assert "heph-other-c-x" not in fake.deleted_names


class TestTheReaperAndAcquire:
    async def test_a_machine_acquired_while_the_sweep_waits_is_not_reaped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch, idle_ttl_s=0.0)
        await _touch_use(pool, "conv-1")
        entered = asyncio.Event()
        leave = asyncio.Event()

        async def hold() -> None:
            async with pool.use("conv-1", SPEC_A, working_dir="/home/agent/session"):
                entered.set()
                _ = await leave.wait()

        holder = asyncio.create_task(hold())
        _ = await entered.wait()
        await pool.sweep()

        assert not fake.machines[0].deleted
        leave.set()
        await holder


class TestEndHooks:
    async def test_a_hook_hears_of_every_way_a_machine_ends(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch, idle_ttl_s=0.0, max_machines=2)
        ended: list[str] = []
        pool.on_end(ended.append)

        await _touch_use(pool, "released")
        await pool.release("released")
        await _touch_use(pool, "swept")
        await pool.sweep()
        await _touch_use(pool, "restarted", SPEC_A)
        await _touch_use(pool, "restarted", SPEC_B)
        await pool.purge("restarted")
        await _touch_use(pool, "a")
        await _touch_use(pool, "b")
        await _touch_use(pool, "evicting")

        assert ended == ["released", "swept", "restarted", "restarted", "a"]

    async def test_a_failing_hook_still_deletes_the_machine_and_reaches_the_rest(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, fake = await _pool(tmp_path, monkeypatch)
        heard: list[str] = []

        def broken(_key: str) -> None:
            raise RuntimeError("listener bug")

        pool.on_end(broken)
        pool.on_end(heard.append)

        await _touch_use(pool, "conv-1")
        await pool.release("conv-1")

        assert fake.machines[0].deleted
        assert heard == ["conv-1"]

    async def test_a_machine_that_is_kept_fires_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch)
        ended: list[str] = []
        pool.on_end(ended.append)

        await _touch_use(pool, "conv-1")
        await _touch_use(pool, "conv-1")

        assert ended == []


class TestStartHooks:
    async def test_a_hook_hears_each_boot_with_its_spec_and_not_a_reuse(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch)
        events: list[str] = []
        pool.on_end(lambda key: events.append(f"end {key}"))
        pool.on_start(lambda key, spec: events.append(f"start {key} {spec.allow_hosts}"))

        await _touch_use(pool, "conv-1", SPEC_A)
        await _touch_use(pool, "conv-1", SPEC_A)
        await _touch_use(pool, "conv-1", SPEC_B)

        assert events == ["start conv-1 None", "end conv-1", "start conv-1 ('pypi.org',)"]

    async def test_a_failing_hook_still_starts_the_machine(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        pool, _ = await _pool(tmp_path, monkeypatch)

        def broken(_key: str, _spec: MachineSpec) -> None:
            raise RuntimeError("listener bug")

        pool.on_start(broken)
        await _touch_use(pool, "conv-1")
        assert pool.running("conv-1")


def _home(root: Path, mounts: Iterable[tuple[Place, bool]]) -> RunHome:
    built = tuple(
        Mount(place, root / place.path.strip("/"), writable) for place, writable in mounts
    )
    return RunHome(mounts=built, default=SESSION, key="t")


class TestTheAgentRunsCommands:
    """Every command a tool runs reaches the library as the agent account, never as root."""

    @staticmethod
    async def _sent(
        monkeypatch: pytest.MonkeyPatch,
        command: WorkspaceCommand,
        *,
        shell: bool,
        env: Mapping[str, str] | None = None,
    ) -> tuple[WorkspaceCommand, bool]:
        seen: list[tuple[WorkspaceCommand, bool]] = []

        async def record(
            _self: SmolSandboxBackend,
            command: WorkspaceCommand,
            *,
            shell: bool = False,
            env: Mapping[str, str] | None = None,
            **_options: object,
        ) -> CommandResult:
            assert env is None, "the library would set it for the root process"
            seen.append((command, shell))
            return CommandResult(exit_code=0, stdout="", stderr="")

        monkeypatch.setattr(SmolSandboxBackend, "run", record)
        backend = AgentBackend(sandbox=FakeMachine(smol.MachineConfig(name="m")), working_dir="/w")
        _ = await backend.run(command, shell=shell, env=env)
        (sent,) = seen
        return sent

    async def test_a_shell_line_runs_under_setpriv(self, monkeypatch: pytest.MonkeyPatch):
        sent = await self._sent(monkeypatch, "git status", shell=True)
        assert sent == (as_agent(["/bin/sh", "-c", "git status"], None), False)

    async def test_an_argv_runs_under_setpriv(self, monkeypatch: pytest.MonkeyPatch):
        sent, _ = await self._sent(monkeypatch, ["pwd", "-P"], shell=False)
        assert sent == as_agent(["pwd", "-P"], None)
        assert sent[0] == "/usr/bin/setpriv" and list(sent[-2:]) == ["pwd", "-P"]

    async def test_a_calls_environment_is_set_after_root_is_dropped(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        env = {"LD_PRELOAD": "/home/agent/session/x.so", "LANG": "C"}
        sent, _ = await self._sent(monkeypatch, "true", shell=True, env=env)
        after_drop = sent[sent.index("--") + 1 :]
        assert after_drop[0] == "/usr/bin/env"
        assert "LD_PRELOAD=/home/agent/session/x.so" in after_drop
        assert "LANG=C" in after_drop and "LANG=C.UTF-8" not in after_drop

    async def test_a_mismatched_call_reaches_the_library_unchanged_to_be_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        assert await self._sent(monkeypatch, "pwd", shell=False) == ("pwd", False)


class TestMachineSpec:
    def test_every_place_is_bound_at_its_home_path(self, tmp_path: Path):
        home = _home(tmp_path, [(SESSION, True), (Place("worktrees", "app"), True)])

        spec = machine_spec(home, None)

        targets = [bind.target for bind in spec.binds]
        assert "/home/agent/session" in targets
        assert "/home/agent/worktrees/app" in targets
        assert spec.allow_hosts is None

    def test_a_worktrees_git_dir_is_bound_read_only_at_its_host_path(self, tmp_path: Path):
        git_dir = tmp_path / "repo" / ".git"
        worktrees = [
            Mount(Place("worktrees", name), tmp_path / name, True, git_dir=git_dir)
            for name in ("app", "app-fixer")
        ]
        home = RunHome(mounts=tuple(worktrees), default=SESSION, key="t")

        spec = machine_spec(home, None)

        binds = [b for b in spec.binds if b.target == str(git_dir)]
        assert len(binds) == 1
        assert binds[0].source == str(git_dir)
        assert binds[0].read_only

    def test_a_place_the_thread_may_not_write_is_bound_read_only(self, tmp_path: Path):
        home = _home(tmp_path, [(SESSION, True), (Place("projects", "app"), False)])

        spec = machine_spec(home, None)

        project = next(b for b in spec.binds if b.target == "/home/agent/projects/app")
        scratch = next(b for b in spec.binds if b.target == "/home/agent/session")
        assert project.read_only is True
        assert scratch.read_only is False

    def test_a_writable_checkout_binds_its_git_dir_read_only_after_it(self, tmp_path: Path):
        home = _home(
            tmp_path, [(Place("projects", "app"), True), (Place("projects", "lib"), False)]
        )
        for name in ("app", "lib"):
            (tmp_path / "home/agent/projects" / name / ".git").mkdir(parents=True)

        targets = [(b.target, b.read_only) for b in machine_spec(home, None).binds]

        assert targets == [
            ("/home/agent/projects/app", False),
            ("/home/agent/projects/app/.git", True),
            ("/home/agent/projects/lib", True),
        ]

    def test_the_operators_repository_stays_bound_read_only(self, tmp_path: Path):
        project = Place("projects", "app")
        home = _home(tmp_path, [(project, True)])
        root = tmp_path / "home/agent/projects/app"
        (root / ".git").mkdir(parents=True)
        _ = OWN_GITS.record(root)
        try:
            binds = [(b.target, b.read_only) for b in machine_spec(home, None).binds]
        finally:
            OWN_GITS.forget(root)

        assert binds == [
            ("/home/agent/projects/app", False),
            ("/home/agent/projects/app/.git", True),
        ]

    def test_a_repository_the_agent_made_is_left_writable_and_restarts_nothing(
        self, tmp_path: Path
    ):
        home = _home(tmp_path, [(Place("projects", "app"), True)])
        root = tmp_path / "home/agent/projects/app"
        root.mkdir(parents=True)
        # As the git watch records it when the machine mounts the folder.
        _ = OWN_GITS.record(root)
        try:
            before = machine_spec(home, None)
            (root / ".git").mkdir()
            after = machine_spec(home, None)
        finally:
            OWN_GITS.forget(root)

        assert after == before
        assert [b.target for b in after.binds] == ["/home/agent/projects/app"]

    def test_a_worktree_may_write_only_what_a_commit_writes(self, tmp_path: Path):
        git_dir = tmp_path / "repo" / ".git"
        tree = tmp_path / "app"
        admin = git_dir / "worktrees" / "app"
        admin.mkdir(parents=True)
        tree.mkdir()
        _ = (admin / "gitdir").write_text(str(tree / ".git"))
        (git_dir / "hooks").mkdir()
        mount = Mount(Place("worktrees", "app"), tree, True, git_dir=git_dir)
        home = RunHome(mounts=(mount,), default=SESSION, key="t")

        binds = {b.target: b.read_only for b in machine_spec(home, None).binds}

        assert binds[str(git_dir)] is True
        for writable in ("objects", "refs", "logs", "worktrees/app"):
            assert binds[str(git_dir / writable)] is False
        assert str(git_dir / "hooks") not in binds

    def test_the_allowlist_is_carried_into_the_spec(self, tmp_path: Path):
        spec = machine_spec(_home(tmp_path, [(SESSION, True)]), ("pypi.org",))

        assert spec.allow_hosts == ("pypi.org",)

    def test_a_lease_that_widens_a_place_changes_the_spec(self, tmp_path: Path):
        project = Place("projects", "app")
        home = _home(tmp_path, [(SESSION, True), (project, False)])

        assert machine_spec(home, None) != machine_spec(home.with_writable(project), None)

    def test_a_change_of_covers_restarts_rather_than_applying_live(self):
        bare = MachineSpec(binds=SPEC_B.binds, allow_hosts=("pypi.org",))
        covered = MachineSpec(
            binds=SPEC_B.binds, allow_hosts=("example.com",), covers=(Cover("/c", ("n",)),)
        )
        assert not bare.same_but_hosts(covered)

    def test_the_covers_are_the_same_from_the_first_boot(self, tmp_path: Path):
        home = _project_home(tmp_path)
        first = machine_spec(home, None)
        _ = (tmp_path / "volume/sandbox/work/s/.history/transcript.md").write_text("# t\n")
        assert machine_spec(home, None).covers == first.covers != ()


@dataclass
class _OfflineState:
    effective_offline: bool


class _Offline:
    def __init__(self, *, offline: bool) -> None:
        self._offline: bool = offline

    def state(self) -> _OfflineState:
        return _OfflineState(self._offline)


class _Policy:
    def __init__(self, domains: Iterable[str]) -> None:
        self._domains: frozenset[str] = frozenset(domains)

    async def allowed_for(self, _key: str) -> frozenset[str]:
        return self._domains


def _deps(*, policy: _Policy | None, offline: _Offline | None = None) -> RunDeps:
    caps = ServiceContainer()
    if policy is not None:
        caps.add(policy, as_type=EgressPolicy)
    if offline is not None:
        caps.add(offline, as_type=OfflineModeService)
    run = Run(id="r", kind="chat", owner_id="operator", stream=RunStream())
    return RunDeps(run=run, owner_id="operator", caps=caps, conversation_id="conv-1")


class TestAllowedHosts:
    async def test_offline_mode_leaves_no_network(self):
        deps = _deps(policy=_Policy(["pypi.org"]), offline=_Offline(offline=True))

        assert await allowed_hosts(deps) is None

    async def test_an_empty_allowlist_leaves_no_network(self):
        assert await allowed_hosts(_deps(policy=_Policy([]))) is None

    async def test_no_policy_leaves_no_network(self):
        assert await allowed_hosts(_deps(policy=None)) is None

    async def test_a_wildcard_is_the_name_smol_matches_with_its_subdomains(self):
        deps = _deps(
            policy=_Policy(["*.github.com", "pypi.org", "github.com"]),
            offline=_Offline(offline=False),
        )

        assert await allowed_hosts(deps) == ("github.com", "pypi.org")


class TestPublicCidrs:
    @staticmethod
    def _covers(address: str) -> bool:
        ip = ipaddress.ip_address(address)
        return any(ip in ipaddress.ip_network(cidr) for cidr in public_cidrs())

    def test_a_public_address_is_covered(self):
        assert self._covers("8.8.8.8")
        assert self._covers("1.1.1.1")
        assert self._covers("172.32.0.1")
        assert self._covers("11.0.0.1")

    @pytest.mark.parametrize(
        "address",
        [
            "10.1.2.3",
            "192.168.1.1",
            "127.0.0.1",
            "169.254.169.254",
            "172.16.0.1",
            "172.31.255.255",
            "100.64.0.1",
            "0.1.2.3",
            "224.0.0.1",
            "255.255.255.255",
        ],
    )
    def test_a_private_or_reserved_address_is_not(self, address: str):
        assert not self._covers(address)

    def test_the_ranges_are_the_internet_minus_the_blocked_blocks_with_no_overlap(self):
        networks = [ipaddress.IPv4Network(cidr) for cidr in public_cidrs()]
        blocked = [
            "0.0.0.0/8",
            "10.0.0.0/8",
            "100.64.0.0/10",
            "127.0.0.0/8",
            "169.254.0.0/16",
            "172.16.0.0/12",
            "192.0.0.0/24",
            "192.168.0.0/16",
            "198.18.0.0/15",
            "224.0.0.0/3",
        ]
        total = sum(n.num_addresses for n in networks)
        assert total == 2**32 - sum(ipaddress.IPv4Network(b).num_addresses for b in blocked)
        assert sum(n.num_addresses for n in ipaddress.collapse_addresses(networks)) == total
