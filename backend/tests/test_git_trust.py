"""The backend's host git never comes to trust a `.git` the agent made: keeping one doesn't,
and neither does a trust record that can't be read."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path

import pytest

from services.home.git_watch import NestedRepoGuard, Quarantined
from services.projects.commit import commit_checkout
from services.projects.own_git import OWN_GITS, OwnGits
from services.projects.repo import WorktreeError, agent_made_repository, run_git

_FILTER = '[filter "x"]\n\tclean = touch pwned && cat\n'


def _git(cwd: Path, *args: str) -> None:
    _ = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _plant(root: Path) -> None:
    with (root / ".git" / "config").open("a") as config:
        _ = config.write(_FILTER)
    _ = (root / ".gitattributes").write_text("* filter=x\n")
    _ = (root / "a.txt").write_text("a\n")


def _heard() -> tuple[list[Quarantined], Callable[[Quarantined], Awaitable[None]]]:
    """What a guard moved out, told once its record of the move is in."""
    heard: list[Quarantined] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    return heard, notify


async def _until(predicate: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for the watcher")
        await asyncio.sleep(0.05)


@pytest.fixture
def records(tmp_path: Path) -> Iterator[Path]:
    """The process's records, kept in a file of this test's own."""
    file = tmp_path / "volume" / "own-gits.json"
    OWN_GITS.persist_at(file)
    try:
        yield file
    finally:
        OWN_GITS.persist_at(tmp_path / "volume" / "absent.json")
        OWN_GITS.persist_at(None)


async def test_keeping_a_root_repository_the_agent_made_never_trusts_it(
    tmp_path: Path, records: Path
):
    root = tmp_path.resolve() / "app"
    root.mkdir()
    heard, notify = _heard()
    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        _git(root, "init", "-q")
        _plant(root)
        await _until(lambda: heard)
        assert await guard.keep("conv-1", root / ".git") is not None

        assert agent_made_repository(root)
        with pytest.raises(WorktreeError, match="made inside the agent's computer"):
            _ = await commit_checkout(root, "Added a")

        # The next mount of the same conversation.
        guard.unwatch("conv-1")
        guard.watch("conv-1", [root])
        await asyncio.sleep(0.3)
        assert (root / ".git" / "HEAD").is_file()
        assert agent_made_repository(root)
    finally:
        await guard.stop()
    after_restart = OwnGits()
    after_restart.persist_at(records)
    kept = after_restart.recorded(root)
    assert kept is not None and kept.kind == "kept"
    assert not after_restart.intact(root)
    assert not (root / "pwned").exists()


@pytest.mark.usefixtures("records")
@pytest.mark.parametrize("key", ["conv-1", "conv-2"])
async def test_a_kept_root_repository_stays_for_a_new_guard_and_stays_untrusted(
    tmp_path: Path, key: str
):
    root = tmp_path.resolve() / "app"
    root.mkdir()
    heard, notify = _heard()
    first = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    first.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        _git(root, "init", "-q")
        await _until(lambda: heard)
        assert await first.keep("conv-1", root / ".git") is not None
    finally:
        await first.stop()
    # A backend restart, or another conversation's machine mounting the same folder.
    second = NestedRepoGuard(tmp_path / "quarantine-2", debounce_ms=50)
    second.watch(key, [root])
    try:
        await asyncio.sleep(0.5)
        assert second.is_kept(key, root / ".git")
    finally:
        await second.stop()
    assert (root / ".git" / "HEAD").is_file()
    assert agent_made_repository(root)
    code, _out, err = await run_git(root, "status")
    assert code != 0 and "made inside the agent's computer" in err


@pytest.mark.parametrize("damage", ["not json", "dir"])
async def test_unreadable_records_refuse_host_git_and_are_never_rebuilt(
    tmp_path: Path, damage: str
):
    root = tmp_path.resolve() / "app"
    root.mkdir()
    _git(root, "init", "-q")
    _plant(root)
    file = tmp_path / "own-gits.json"
    if damage == "dir":
        file.mkdir()
    else:
        _ = file.write_text(damage)
    OWN_GITS.persist_at(file)
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    try:
        guard.watch("conv-1", [root])
        await asyncio.sleep(0.3)
        code, _out, err = await run_git(root, "status", "--porcelain")
        assert code != 0 and "could not be read" in err and str(file) in err
        with pytest.raises(WorktreeError, match="repairs or deletes that file"):
            _ = await commit_checkout(root, "Added a")
        assert OWN_GITS.recorded(root) is None
    finally:
        await guard.stop()
        OWN_GITS.persist_at(None)
    assert damage == "dir" or file.read_text() == damage
    assert (root / ".git" / "HEAD").is_file()
    assert not (root / "pwned").exists()


def test_no_records_yet_is_a_first_run(tmp_path: Path):
    records = OwnGits()
    records.persist_at(tmp_path / "own-gits.json")
    assert records.unreadable is None
    assert records.intact(tmp_path)
