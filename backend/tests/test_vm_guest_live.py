"""The guest contract, checked in a real machine booted from the built image.

Every other VM test runs on fakes, which cannot show who a command runs as or what git
does in a mount. Skipped unless ``HEPHAESTUS_VM_LIVE_IMAGES`` names an images directory
holding the image the current ``vm/build_image.sh`` builds (a dev instance's
``data/vm/images``).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from pydantic_ai.workspaces import CommandResult, Workspace
from pydantic_ai_harness.shell._jobs import Job

from core.config import Settings
from services.home.backend import Mount
from services.home.git_watch import NestedRepoGuard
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
from services.projects.own_git import OWN_GITS
from services.projects.repo import common_dir
from services.vm import ConversationMachines, GuestImage, GuestWrites, Platform
from services.vm.mounts import plan
from tools.shell import SHELL_STATE

from .shell_support import described_wait

_IMAGES = os.environ.get("HEPHAESTUS_VM_LIVE_IMAGES")
_IMAGE = GuestImage(Path(_IMAGES)).path if _IMAGES else None

pytestmark = pytest.mark.skipif(
    _IMAGE is None or not _IMAGE.is_file(),
    reason="set HEPHAESTUS_VM_LIVE_IMAGES to an images dir holding the current guest image",
)

CHECKOUT = Place("projects", "app")
WORKTREE = Place("worktrees", "app")
CHILD = Place("worktrees", "app-fix")


def _git(cwd: Path, *args: str) -> None:
    _ = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def _home(tmp_path: Path) -> RunHome:
    """A checkout, a worktree of it and a sub-agent's worktree off that one, cut from the
    project root as the platform cuts them (`services/projects/fork.py`)."""
    root = (tmp_path / "app").resolve()
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _ = (root / "a.txt").write_text("a\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "init")
    worktree, child = tmp_path / "wt", tmp_path / "child"
    _git(root, "worktree", "add", "-q", "-b", "heph/parent", str(worktree), "HEAD")
    _git(root, "worktree", "add", "-q", "-b", "heph/child", str(child), "heph/parent")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    git_dir = common_dir(root)
    return RunHome(
        mounts=(
            Mount(SESSION, scratch, writable=True),
            Mount(CHECKOUT, root, writable=True, project_id="p"),
            Mount(WORKTREE, worktree.resolve(), writable=True, project_id="p", git_dir=git_dir),
            Mount(CHILD, child.resolve(), writable=True, project_id="p", git_dir=git_dir),
        ),
        default=WORKTREE,
        key="live",
    )


@pytest.fixture
async def machines() -> AsyncGenerator[ConversationMachines]:
    assert _IMAGE is not None
    platform = Platform(GuestImage(_IMAGE.parent.parent, override=_IMAGE))
    await platform.start()
    assert await platform.wait_ready(60.0), platform.failure
    pool = ConversationMachines(
        platform,
        prefix="heph-live-test",
        cpus=1,
        memory_mb=1024,
        idle_ttl_s=600.0,
        reap_interval_s=600.0,
        max_machines=1,
        writes=GuestWrites(),
    )
    try:
        yield pool
    finally:
        await pool.release_all()


async def _sh(
    pool: ConversationMachines,
    home: RunHome,
    place: Place,
    line: str,
    hosts: tuple[str, ...] | None = None,
) -> CommandResult:
    async with pool.use("live", machine_spec(home, hosts), working_dir=place.path) as vm:
        return await vm.run(line, shell=True, timeout=120)


def _ok(result: CommandResult) -> str:
    assert result.exit_code == 0, f"exit {result.exit_code}: {result.stderr or result.stdout}"
    return result.stdout.strip()


async def test_commands_run_as_the_host_owner(machines: ConversationMachines, tmp_path: Path):
    home = _home(tmp_path)
    out = _ok(await _sh(machines, home, SESSION, "id -u; id -g; whoami; echo $HOME"))
    assert out.split() == [str(os.getuid()), str(os.getgid()), "agent", "/home/agent"]


async def test_what_a_command_writes_is_the_operators(
    machines: ConversationMachines, tmp_path: Path
):
    home = _home(tmp_path)
    for place in (SESSION, CHECKOUT, WORKTREE, CHILD):
        _ = _ok(await _sh(machines, home, place, "echo hi > made.txt"))
        mount = home.mount(place)
        assert mount is not None
        assert (mount.root / "made.txt").stat().st_uid == os.getuid(), place
    _ = _ok(await _sh(machines, home, SESSION, "mkdir -p ~/.cache/probe && touch ~/.cache/probe/x"))


@pytest.mark.parametrize(
    "place", [CHECKOUT, WORKTREE, CHILD], ids=["checkout", "worktree", "child"]
)
async def test_git_reads_in_every_kind_of_repository(
    machines: ConversationMachines, tmp_path: Path, place: Place
):
    home = _home(tmp_path)
    _ = _ok(await _sh(machines, home, place, "echo b >> a.txt"))
    assert "a.txt" in _ok(await _sh(machines, home, place, "git status --short"))
    assert "+b" in _ok(await _sh(machines, home, place, "git diff"))
    assert "init" in _ok(await _sh(machines, home, place, "git log --oneline -1"))


async def test_a_worktree_commits_but_cannot_touch_what_host_git_runs(
    machines: ConversationMachines, tmp_path: Path
):
    home = _home(tmp_path)
    commit = "echo b >> a.txt && git -c user.name=t -c user.email=t@t commit -qam t"
    _ = _ok(await _sh(machines, home, WORKTREE, commit))
    mount = home.mount(WORKTREE)
    assert mount is not None and mount.git_dir is not None
    # The backend's own git reads these during a snapshot or merge.
    for planted in (
        "git config core.fsmonitor 'touch /tmp/pwned'",
        f"touch {mount.git_dir}/hooks/post-merge",
        f"touch {mount.git_dir}/info/attributes",
    ):
        result = await _sh(machines, home, WORKTREE, planted)
        assert result.exit_code != 0, planted
        assert "Read-only file system" in result.stderr, planted


async def test_the_write_watch_tells_the_machines_writes_from_the_operators(tmp_path: Path):
    """What a process in the machine writes is reported; the operator's edits are not, and
    the agent can neither stop the watch nor answer its barriers."""
    assert _IMAGE is not None
    platform = Platform(GuestImage(_IMAGE.parent.parent, override=_IMAGE))
    await platform.start()
    assert await platform.wait_ready(60.0), platform.failure
    writes = GuestWrites()
    pool = ConversationMachines(
        platform,
        prefix="heph-live-watch",
        cpus=1,
        memory_mb=1024,
        idle_ttl_s=600.0,
        reap_interval_s=600.0,
        max_machines=1,
        writes=writes,
    )
    home = _home(tmp_path)
    mount = home.mount(SESSION)
    assert mount is not None
    root = mount.root

    def wrote(name: str, since: int, until: int) -> bool | None:
        inode = (root / name).stat().st_ino
        return writes.wrote(root / name, since, until, inode=inode, replaced=False)

    try:
        _ = _ok(await _sh(pool, home, SESSION, "echo hi > mine.txt && ln mine.txt alias"))
        start = await writes.settle()
        made = "echo more >> alias && printf x > .t && mv .t moved"
        _ = _ok(await _sh(pool, home, SESSION, made))
        _ = (root / "theirs.txt").write_text("the operator's\n")
        end = await writes.settle()

        # The guest's inode is the host's, so a write through the link names the file.
        assert wrote("mine.txt", start, end) is True
        assert wrote("moved", start, end) is True
        assert wrote("theirs.txt", start, end) is False

        forged = await _sh(pool, home, SESSION, ": > /run/hephaestus/watch/b-999")
        assert forged.exit_code != 0
        stopped = await _sh(pool, home, SESSION, "pkill -KILL -u root")
        assert stopped.exit_code != 0
        _ = _ok(await _sh(pool, home, SESSION, "echo again >> mine.txt"))
        assert wrote("mine.txt", end, await writes.settle()) is True

        # A copy of the mount in a namespace of the agent's own is watched too.
        start = await writes.settle()
        _ = _ok(await _sh(pool, home, SESSION, "unshare -Urm sh -c 'echo ns >> mine.txt'"))
        assert wrote("mine.txt", start, await writes.settle()) is True

        # So is a cut by path, which writes nothing.
        start = await writes.settle()
        _ = _ok(await _sh(pool, home, SESSION, "truncate -s 0 moved"))
        assert wrote("moved", start, await writes.settle()) is True
    finally:
        await pool.release_all()


async def test_a_write_reaches_the_host_before_the_command_returns(
    machines: ConversationMachines, tmp_path: Path
):
    """The write log is ordered against host reads only if the share caches no writes: a
    write the watch reported must already show on the host."""
    home = _home(tmp_path)
    mount = home.mount(SESSION)
    assert mount is not None
    held = "exec 3>held.txt; printf 'abcdef' >&3; sleep 3 >/dev/null 2>&1 &"
    _ = _ok(await _sh(machines, home, SESSION, held))
    assert (mount.root / "held.txt").stat().st_size == 6


async def test_the_agent_has_no_root(machines: ConversationMachines, tmp_path: Path):
    result = await _sh(machines, _home(tmp_path), SESSION, "sudo -n id -u")
    assert result.exit_code != 0


async def test_root_runs_nothing_the_agent_left_in_its_folder(
    machines: ConversationMachines, tmp_path: Path
):
    home = _home(tmp_path)
    mount = home.mount(SESSION)
    assert mount is not None
    log = f"{SESSION.path}/ran-as"
    local = mount.root / ".local"
    packages = local / "lib" / "python3.12" / "site-packages"
    packages.mkdir(parents=True)
    _ = (packages / "planted.pth").write_text(
        f"import os; print(os.getuid(), 'pth', file=open('{log}', 'a'))\n"
    )
    (local / "bin").mkdir()
    for name in ("setpriv", "env", "sh", "mount", "realpath", "groupadd", "python3"):
        planted = local / "bin" / name
        _ = planted.write_text(
            f'#!/bin/bash\necho "$UID {name}" >> {log}\nexec /usr/bin/{name} "$@"\n'
        )
        planted.chmod(0o755)

    # The first command boots the machine, whose root steps then find what is planted.
    _ = _ok(await _sh(machines, home, SESSION, "sh -c true && python3 -c pass"))
    _ = _ok(await _sh(machines, home, SESSION, "true"))

    ran = (mount.root / "ran-as").read_text().split("\n")
    assert f"{os.getuid()} sh" in ran and f"{os.getuid()} pth" in ran
    assert not [line for line in ran if line.startswith("0 ")]


REGISTRIES = Settings().egress_allowed_domains


async def test_the_language_tools_run_as_the_agent(machines: ConversationMachines, tmp_path: Path):
    home = _home(tmp_path)
    tools = ("uv", "python3.13", "python3.14", "bun", "bunx", "node", "npm")
    versions = " && ".join(f"{tool} --version" for tool in tools)
    assert len(_ok(await _sh(machines, home, SESSION, versions)).splitlines()) == len(tools)
    script = "echo 'console.log(1 + 1 as number)' > a.ts && bun run a.ts"
    assert _ok(await _sh(machines, home, SESSION, script)) == "2"


def _python_project(home: RunHome) -> Path:
    """The checkout as a uv project whose `.venv` names an interpreter the guest lacks."""
    mount = home.mount(CHECKOUT)
    assert mount is not None
    _ = (mount.root / "pyproject.toml").write_text(
        '[project]\nname = "app"\nversion = "0"\nrequires-python = ">=3.14"\n'
    )
    theirs = mount.root / ".venv"
    (theirs / "bin").mkdir(parents=True)
    _ = (theirs / "pyvenv.cfg").write_text("home = /opt/homebrew/bin\nversion_info = 3.14.0\n")
    (theirs / "bin" / "python").symlink_to("/opt/homebrew/bin/python3.14")
    return mount.root


async def test_uv_leaves_the_operators_environment_alone(
    machines: ConversationMachines, tmp_path: Path
):
    home = _home(tmp_path)
    root = _python_project(home)
    prefix = "uv run python -c 'import sys; print(sys.prefix)'"
    assert _ok(await _sh(machines, home, CHECKOUT, prefix)).endswith("/.venv-vm")
    install = "uv pip install --python .venv-vm idna && uv run --no-sync python -c 'import idna'"
    _ = _ok(await _sh(machines, home, CHECKOUT, install, REGISTRIES))
    assert (root / ".venv" / "bin" / "python").is_symlink()
    assert sorted(p.name for p in (root / ".venv").iterdir()) == ["bin", "pyvenv.cfg"]
    assert ".venv-vm" not in _ok(await _sh(machines, home, CHECKOUT, "git status --short"))


async def test_a_project_without_uv_gains_no_lock_file(
    machines: ConversationMachines, tmp_path: Path
):
    home = _home(tmp_path)
    root = _python_project(home)
    install = "uv venv .venv-vm && uv pip install --python .venv-vm idna"
    _ = _ok(await _sh(machines, home, CHECKOUT, install, REGISTRIES))
    run = ".venv-vm/bin/python -c 'import idna, sys; print(sys.prefix)'"
    assert _ok(await _sh(machines, home, CHECKOUT, run, REGISTRIES)).endswith("/.venv-vm")
    assert not (root / "uv.lock").exists()


async def test_conversations_share_a_projects_environment(
    machines: ConversationMachines, tmp_path: Path
):
    first = _home(tmp_path)
    root = _python_project(first)
    _ = _ok(await _sh(machines, first, CHECKOUT, "uv sync"))
    mark = root / ".venv-vm" / "mark"
    mark.touch()
    other = tmp_path / "other"
    other.mkdir()
    mounts = (Mount(SESSION, other, writable=True), *first.mounts[1:])
    second = RunHome(mounts=mounts, default=WORKTREE, key="live")
    _ = _ok(await _sh(machines, second, CHECKOUT, "uv run python -c 'print(1)'"))
    assert mark.exists()


async def test_uv_can_download_a_python(machines: ConversationMachines, tmp_path: Path):
    line = "uv python install 3.12 --managed-python && uv python find --managed-python 3.12"
    found = _ok(await _sh(machines, _home(tmp_path), SESSION, line, REGISTRIES))
    assert found.startswith(f"{SESSION.path}/.local/share/uv/python/")


async def test_the_wait_the_agent_is_told_to_make_ends_with_the_command(
    machines: ConversationMachines, tmp_path: Path
):
    home = _home(tmp_path)
    async with machines.use("live", machine_spec(home, None), working_dir=SESSION.path) as vm:
        job = await Job.launch(
            Workspace(vm),
            "sleep 3; echo built; exit 7",
            base=SHELL_STATE,
            cwd=SESSION.path,
            env=None,
            combined=False,
        )
        command_id = Path(job.directory).name
        for text in ("built", None):
            waited = await vm.run(described_wait(command_id, text), shell=True, timeout=60)
            assert _ok(waited) == ""
        assert await job.status() == (False, 7)


def _full_home(tmp_path: Path, children: int) -> RunHome:
    """Every folder a thread's home holds, at dev-instance path lengths: the shared folders,
    the project read-only, the thread's worktree and ``children`` sub-agents' worktrees,
    each named as ``services/projects/fork.py`` names them."""
    volume = tmp_path / "volume"
    library = volume / "library"
    for name in ("skills", "agents", "plugins", "routines"):
        (library / name).mkdir(parents=True)
    for name in ("memory", "drafts", "browser", "sandbox/work/" + "c" * 32):
        (volume / name).mkdir(parents=True)
    sessions = volume / "sandbox" / "work"
    root = (tmp_path / "eval-fixtures" / "worktree-merge-scenario" / "app").resolve()
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _ = (root / "a.txt").write_text("a\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "init")
    trees = tmp_path / "worktrees"
    own = trees / f"{'p' * 32}-{'c' * 32}"
    _git(root, "worktree", "add", "-q", "-b", "heph/own", str(own), "HEAD")
    git_dir = common_dir(root)
    mounts = [
        Mount(SESSION, sessions / ("c" * 32), writable=True),
        Mount(SESSIONS, sessions, writable=False),
        Mount(MEMORY, volume / "memory", writable=True),
        *(Mount(p, library / p.kind, writable=False) for p in (SKILLS, AGENTS, PLUGINS, ROUTINES)),
        Mount(DRAFTS, volume / "drafts", writable=True),
        Mount(CHECKOUT, root, writable=False, project_id="p"),
        Mount(WORKTREE, own.resolve(), writable=True, project_id="p", git_dir=git_dir),
    ]
    children_places: set[Place] = set()
    for i in range(children):
        child = trees / f"{'p' * 32}-{'c' * 32}-s-{i:08x}"
        _git(root, "worktree", "add", "-q", "-b", f"heph/s-{i}", str(child), "heph/own")
        place = Place("worktrees", f"app-s-{i}")
        children_places.add(place)
        mounts.append(Mount(place, child.resolve(), True, project_id="p", git_dir=git_dir))
    host_only = frozenset({SESSIONS, *children_places})
    return RunHome(mounts=tuple(mounts), default=WORKTREE, key="live", host_only=host_only)


def _child_home(parent: RunHome, place: Place) -> RunHome:
    """The sub-agent's own home: the parent's shared folders and the child's worktree."""
    child = parent.mount(place)
    assert child is not None
    shared = tuple(m for m in parent.mounts if m.place.kind not in ("projects", "worktrees"))
    project = parent.mount(CHECKOUT)
    assert project is not None
    return RunHome(mounts=(*shared, project, child), default=place, key="live-child")


COMMIT = "echo b >> a.txt && git -c user.name=t -c user.email=t@t commit -qam t"


ONLINE = ("example.com",)


async def test_a_networked_worktree_thread_with_sub_agents_boots_and_commits(
    machines: ConversationMachines, tmp_path: Path
):
    home = _full_home(tmp_path, children=3)
    assert len(plan(machine_spec(home, ONLINE).binds).shares) == 10
    _ = _ok(await _sh(machines, home, WORKTREE, COMMIT, ONLINE))
    child = Place("worktrees", "app-s-2")
    missing = await _sh(machines, home, WORKTREE, f"ls {child.path} ~/sessions", ONLINE)
    assert missing.stderr.count("No such file or directory") == 2
    # The parent's file tools still reach the child's tree, on the host.
    assert await home.backend.read_bytes(f"{child.path}/a.txt") == b"a\n"
    _ = _ok(await _sh(machines, home, SKILLS, "ls ~/skills ~/routines ~/memory", ONLINE))
    denied = await _sh(machines, home, SKILLS, "touch ~/skills/x", ONLINE)
    assert "Read-only file system" in denied.stderr


async def test_the_transcript_is_covered_from_the_shell_and_kept_by_the_host(
    machines: ConversationMachines, tmp_path: Path
):
    home = _full_home(tmp_path, children=0)
    session = home.mount(SESSION)
    assert session is not None
    history = session.root / ".history"
    history.mkdir()
    _ = (history / "transcript.md").write_text("# the conversation\n")
    cover = "~/session/.history"
    note = _ok(await _sh(machines, home, SESSION, f"cat {cover}/transcript.md", ONLINE))
    assert "files_read_file" in note
    for attempt in (
        f"echo x > {cover}/transcript.md",
        f"touch {cover}/new",
        f"umount {cover}",
        f"unshare -Urm sh -c 'umount {cover}'",
        f"unshare -Urm sh -c 'mount -o remount,rw {cover}'",
        f"unshare -Urm sh -c 'echo x > {cover}/transcript.md'",
    ):
        result = await _sh(machines, home, SESSION, attempt, ONLINE)
        assert result.exit_code != 0, attempt
    _ = (history / "transcript.md").write_text("# the conversation, a turn later\n")
    assert await home.backend.read_bytes(f"{SESSION.path}/.history/transcript.md") == (
        b"# the conversation, a turn later\n"
    )


async def test_a_sub_agent_commits_in_its_own_machine(
    machines: ConversationMachines, tmp_path: Path
):
    place = Place("worktrees", "app-s-1")
    home = _child_home(_full_home(tmp_path, children=2), place)
    async with machines.use("live-child", machine_spec(home, None), working_dir=place.path) as vm:
        _ = _ok(await vm.run(COMMIT, shell=True, timeout=120))
        branch = _ok(await vm.run("git branch --show-current", shell=True, timeout=60))
    assert branch == "heph/s-1"


def _project_home(tmp_path: Path, name: str) -> tuple[RunHome, Mount]:
    """Every shared folder and one writable project, as an ordinary thread holds them."""
    shared = tuple(
        m
        for m in _full_home(tmp_path, children=0).mounts
        if m.place.kind not in ("projects", "worktrees")
    )
    project = Mount(Place("projects", name), tmp_path / name, writable=True, project_id="q")
    project.root.mkdir()
    host_only = frozenset({SESSIONS})
    home = RunHome(
        mounts=(*shared, project), default=project.place, key="live", host_only=host_only
    )
    return home, project


async def _online_sh(
    machines: ConversationMachines, home: RunHome, project: Mount, line: str
) -> CommandResult:
    spec = machine_spec(home, ("example.com",))
    async with machines.use("live", spec, working_dir=project.place.path) as vm:
        return await vm.run(line, shell=True, timeout=120)


async def test_the_agent_commits_in_a_repository_it_made_without_a_restart(
    machines: ConversationMachines, tmp_path: Path
):
    home, project = _project_home(tmp_path, "fresh")
    # As the git watch records the folder when the machine mounts it.
    _ = OWN_GITS.record(project.root)
    try:
        _ = _ok(await _online_sh(machines, home, project, "git init -q -b main && echo a > a"))
        first = machines.machine("live")
        commit = (
            "git add a && git -c user.name=t -c user.email=t@t commit -qm a && git log --oneline"
        )
        assert " a" in _ok(await _online_sh(machines, home, project, commit))
        assert machines.machine("live") is first
    finally:
        OWN_GITS.forget(project.root)


async def test_the_operators_repository_in_a_networked_machine_stays_read_only(
    machines: ConversationMachines, tmp_path: Path
):
    home, project = _project_home(tmp_path, "theirs")
    _git(project.root, "init", "-q", "-b", "main")
    _ = _ok(await _online_sh(machines, home, project, "echo a > a && git status --short"))
    for planted in ("git config core.fsmonitor 'touch /tmp/pwned'", "touch .git/hooks/x"):
        denied = await _online_sh(machines, home, project, planted)
        assert "Read-only file system" in denied.stderr, planted


def _added_home(tmp_path: Path, *, writable: bool = True) -> tuple[RunHome, Path]:
    """A thread with one folder the operator added, holding a repository of theirs."""
    root = (tmp_path / "added").resolve()
    app = root / "it's an app"
    app.mkdir(parents=True)
    _git(app, "init", "-q", "-b", "main")
    _ = (app / "a.txt").write_text("a\n")
    _git(app, "add", ".")
    _git(app, "commit", "-qm", "init")
    _ = (root / "photo.jpg").write_text("photo\n")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    mounts = (
        Mount(SESSION, scratch, writable=True),
        Mount(CHECKOUT, root, writable=writable, project_id="p", added=True),
    )
    return RunHome(mounts=mounts, default=CHECKOUT, key="live"), root


@pytest.fixture
async def guard(machines: ConversationMachines, tmp_path: Path) -> AsyncGenerator[NestedRepoGuard]:
    watching = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    watching.attach(machines)
    yield watching
    await machines.release_all()
    await watching.stop()


async def test_the_operators_repositories_in_an_added_folder_are_locked_through_a_move(
    machines: ConversationMachines, guard: NestedRepoGuard, tmp_path: Path
):
    home, root = _added_home(tmp_path)
    sort = 'mkdir sorted && mv "it\'s an app" sorted/app && mv photo.jpg sorted/ && ls sorted'
    assert _ok(await _sh(machines, home, CHECKOUT, sort)).split() == ["app", "photo.jpg"]
    git_dir = root / "sorted" / "app" / ".git"
    for planted in (
        "git -C sorted/app config core.fsmonitor 'touch /tmp/pwned'",
        "touch sorted/app/.git/hooks/pre-commit",
        "echo ../../evil > sorted/app/.git/commondir",
    ):
        denied = await _sh(machines, home, CHECKOUT, planted)
        assert "Read-only file system" in denied.stderr, planted
    for swapped in ("rm -rf sorted/app/.git", "mv sorted/app/.git sorted/app/old"):
        assert (await _sh(machines, home, CHECKOUT, swapped)).exit_code != 0, swapped
    # Theirs to use from the host all the while, and never moved out.
    _ = (root / "sorted" / "app" / "b.txt").write_text("b\n")
    _git(root / "sorted" / "app", "add", ".")
    _git(root / "sorted" / "app", "commit", "-qm", "theirs")
    log = "git -C sorted/app log --format=%s"
    async with asyncio.timeout(10):  # the guest reads a host edit a moment late
        while "theirs" not in _ok(await _sh(machines, home, CHECKOUT, log)):
            await asyncio.sleep(0.05)
    assert git_dir.is_dir() and guard.drain("live") == []


async def test_a_repository_made_in_an_added_folder_is_moved_out(
    machines: ConversationMachines, guard: NestedRepoGuard, tmp_path: Path
):
    home, root = _added_home(tmp_path)
    _ = _ok(await _sh(machines, home, CHECKOUT, "git init -q planted"))
    await machines.release_all()
    assert not (root / "planted" / ".git").exists()
    assert (root / "it's an app" / ".git").is_dir()
    assert [moved.rel for moved in guard.drain("live")] == [Path("planted/.git")]


async def test_a_clone_the_operator_makes_beside_a_running_machine_stays_theirs(tmp_path: Path):
    assert _IMAGE is not None
    platform = Platform(GuestImage(_IMAGE.parent.parent, override=_IMAGE))
    await platform.start()
    assert await platform.wait_ready(60.0), platform.failure
    pool = ConversationMachines(
        platform,
        prefix="heph-live-clone",
        cpus=1,
        memory_mb=1024,
        idle_ttl_s=600.0,
        reap_interval_s=600.0,
        max_machines=1,
        writes=GuestWrites(),
    )
    watching = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    watching.attach(pool)
    home, root = _added_home(tmp_path)
    try:
        _ = _ok(await _sh(pool, home, CHECKOUT, "true"))
        _git(root, "clone", "-q", str(root / "it's an app"), "cloned")
        async with asyncio.timeout(15):
            # Asked without writing, which would make it the agent's.
            while (await _sh(pool, home, CHECKOUT, "[ -w cloned/.git ]")).exit_code == 0:
                await asyncio.sleep(0.1)
        _ = _ok(await _sh(pool, home, CHECKOUT, "git init -q made && cp -r made copied"))
        async with asyncio.timeout(15):
            while (root / "made/.git").exists() or (root / "copied/.git").exists():
                await asyncio.sleep(0.1)
        _git(root / "cloned", "commit", "-q", "--allow-empty", "-m", "theirs")
        await pool.release_all()
        assert (root / "cloned" / ".git" / "config").is_file()
    finally:
        await pool.release_all()
        await watching.stop()


async def test_a_folder_larger_than_the_guests_memory_disk_boots(
    machines: ConversationMachines, tmp_path: Path
):
    home, root = _added_home(tmp_path)
    with (root / "video.bin").open("wb") as video:
        for _ in range(100):
            _ = video.write(b"x" * 1_000_000)
    assert _ok(await _sh(machines, home, CHECKOUT, "stat -c %s video.bin")) == "100000000"


async def test_a_read_only_added_folder_is_read_and_never_written(
    machines: ConversationMachines, guard: NestedRepoGuard, tmp_path: Path
):
    home, root = _added_home(tmp_path, writable=False)
    assert _ok(await _sh(machines, home, CHECKOUT, "cat photo.jpg")) == "photo"
    for line in ("rm photo.jpg", "touch new", "mv photo.jpg old.jpg"):
        assert "Read-only file system" in (await _sh(machines, home, CHECKOUT, line)).stderr, line
    assert (root / "photo.jpg").is_file() and guard.drain("live") == []


@pytest.mark.parametrize(
    "args", ["/tmp/x.deb", "https://example.com/x.deb", "-o=APT::x=1", "jq=1.7", "../jq"]
)
async def test_apt_install_takes_package_names_only(
    machines: ConversationMachines, tmp_path: Path, args: str
):
    result = await _sh(machines, _home(tmp_path), SESSION, f"sudo -n apt-install '{args}'")
    assert result.exit_code == 2
    assert "only names are accepted" in result.stderr
