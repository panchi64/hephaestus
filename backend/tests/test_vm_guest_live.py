"""The guest contract, checked in a real machine booted from the built image.

Every other VM test runs on fakes, which cannot show who a command runs as or what git
does in a mount. Skipped unless ``HEPHAESTUS_VM_LIVE_IMAGES`` names an images directory
holding the image the current ``vm/build_image.sh`` builds (a dev instance's
``data/vm/images``).
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from pydantic_ai.workspaces import CommandResult

from services.home.backend import Mount
from services.home.paths import SESSION, Place
from services.home.table import RunHome
from services.home.workspace import machine_spec
from services.projects.repo import common_dir
from services.vm import ConversationMachines, GuestImage, GuestWrites, Platform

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
    )
    try:
        yield pool
    finally:
        await pool.release_all()


async def _sh(pool: ConversationMachines, home: RunHome, place: Place, line: str) -> CommandResult:
    async with pool.use("live", machine_spec(home, None), working_dir=place.path) as vm:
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


@pytest.mark.parametrize(
    "args", ["/tmp/x.deb", "https://example.com/x.deb", "-o=APT::x=1", "jq=1.7", "../jq"]
)
async def test_apt_install_takes_package_names_only(
    machines: ConversationMachines, tmp_path: Path, args: str
):
    result = await _sh(machines, _home(tmp_path), SESSION, f"sudo -n apt-install '{args}'")
    assert result.exit_code == 2
    assert "only names are accepted" in result.stderr
