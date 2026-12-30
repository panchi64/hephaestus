"""The nested repository guard keeps its records when a step that uses them fails."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

import pytest

from services.home.git_watch import NestedRepoGuard, Quarantined
from services.projects.own_git import OwnGits


def _nest(root: Path, marker: str) -> Path:
    vendor = root / "vendor"
    vendor.mkdir(exist_ok=True)
    _ = subprocess.run(["git", "init", "-q"], cwd=vendor, check=True, capture_output=True)
    _ = (vendor / ".git" / "marker").write_text(marker)
    return vendor / ".git"


async def _until(predicate: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for the watcher")
        await asyncio.sleep(0.05)


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    return root.resolve()


def test_un_keeping_a_root_never_takes_what_is_there_now_for_its_own(tmp_path: Path):
    root = _root(tmp_path)
    records = OwnGits()
    _ = records.record(root)
    assert records.keep(root)
    _ = subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)

    records.unkeep(root)

    recorded = records.recorded(root)
    assert recorded is not None and recorded.kind == "none"
    assert not records.intact(root)


async def test_a_failed_move_back_keeps_the_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = _root(tmp_path)
    heard: list[Quarantined] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    def fail(*_args: object) -> NoReturn:
        raise OSError("disk full")

    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        nested = _nest(root, "one")
        await _until(lambda: heard)
        with monkeypatch.context() as patched:
            patched.setattr("services.home.git_watch.move_in", fail)
            with pytest.raises(OSError, match="disk full"):
                _ = await guard.keep("conv-1", nested)
        assert not guard.is_kept("conv-1", nested)

        assert await guard.keep("conv-1", nested) == heard[0]
        assert (nested / "marker").read_text() == "one"
        assert guard.is_kept("conv-1", nested)
    finally:
        await guard.stop()


async def test_both_copies_of_a_recreated_repository_can_be_moved_back(tmp_path: Path):
    root = _root(tmp_path)
    heard: list[Quarantined] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        nested = _nest(root, "one")
        await _until(lambda: len(heard) == 1)
        _ = _nest(root, "two")
        await _until(lambda: len(heard) == 2)

        assert await guard.keep("conv-1", nested) == heard[1]
        assert (nested / "marker").read_text() == "two"
        shutil.rmtree(nested)
        assert await guard.keep("conv-1", nested) == heard[0]
        assert (nested / "marker").read_text() == "one"
    finally:
        await guard.stop()


async def test_a_watch_that_died_is_started_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = _root(tmp_path)
    heard: list[Quarantined] = []
    died: list[bool] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    def broken(*_args: object, **_kwargs: object) -> NoReturn:
        died.append(True)
        raise OSError("folder gone")

    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    with monkeypatch.context() as patched:
        patched.setattr("services.home.git_watch.RustNotify", broken)
        guard.watch("conv-1", [root])
        await _until(lambda: died)
        await asyncio.sleep(0.05)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        _ = _nest(root, "one")
        await _until(lambda: heard, timeout=5.0)
    finally:
        await guard.stop()
