"""The nested-repository guard: a `.git` made inside a shared folder is moved out, and the
checkout's own repository and its submodules are left alone."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from services.home.git_watch import (
    NestedRepoGuard,
    Quarantined,
    is_own_submodule,
    nested_git,
    shared_roots,
)
from services.vm.machines import Bind, MachineSpec

ROOT = Path("/host/app")


@pytest.mark.parametrize(
    ("changed", "nested"),
    [
        ("vendor/lib/.git", "vendor/lib/.git"),
        ("vendor/lib/.git/hooks/pre-commit", "vendor/lib/.git"),
        ("a/.git/b/.git/config", "a/.git"),
        ("vendor/lib/.GIT/config", "vendor/lib/.GIT"),
        (".Git/config", None),
        ("src/refs/types.ts", None),
        (".git/config", None),
        (".git/hooks/pre-commit", None),
        ("src/.github/workflows/ci.yml", None),
        ("src/main.py", None),
    ],
)
def test_a_change_names_the_nested_repository_it_falls_in(changed: str, nested: str | None):
    expected = ROOT / nested if nested is not None else None
    assert nested_git(ROOT, ROOT / changed) == expected


def test_a_path_outside_the_root_is_not_nested():
    assert nested_git(ROOT, Path("/host/other/.git")) is None


def test_only_writable_projects_and_worktrees_are_shared():
    spec = MachineSpec(
        binds=(
            Bind("/host/app", "/home/agent/projects/app", False),
            Bind("/host/app/.git", "/home/agent/projects/app/.git", True),
            Bind("/host/docs", "/home/agent/projects/docs", True),
            Bind("/host/wt", "/home/agent/worktrees/app-fix", False),
            Bind("/host/scratch", "/home/agent/scratch", False),
            Bind("/host/repo/.git/objects", "/host/repo/.git/objects", False),
        ),
        allow_hosts=None,
    )
    assert shared_roots(spec) == [Path("/host/app"), Path("/host/wt")]


def _git(cwd: Path, *args: str) -> None:
    _ = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_a_submodule_link_into_the_checkout_is_its_own(tmp_path: Path):
    root = tmp_path / "app"
    (root / ".git" / "modules" / "lib").mkdir(parents=True)
    (root / "lib").mkdir()
    link = root / "lib" / ".git"
    _ = link.write_text("gitdir: ../.git/modules/lib\n")
    assert is_own_submodule(root, link)
    _ = link.write_text(f"gitdir: {tmp_path / 'elsewhere'}\n")
    assert not is_own_submodule(root, link)


async def _until(predicate: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for the watcher")
        await asyncio.sleep(0.05)


async def test_a_nested_repository_is_moved_out_and_reported(tmp_path: Path):
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    heard: list[Quarantined] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        (root / "vendor").mkdir()
        _ = (root / "vendor" / "notes.md").write_text("kept\n")
        _git(root / "vendor", "init", "-q")
        await _until(lambda: heard)
    finally:
        await guard.stop()

    assert not (root / "vendor" / ".git").exists()
    assert (root / "vendor" / "notes.md").read_text() == "kept\n"
    assert (root / ".git" / "HEAD").is_file()
    moved = heard[0]
    assert moved.rel == Path("vendor/.git")
    assert (moved.kept_at / "HEAD").is_file()
    assert moved.kept_at.is_relative_to(tmp_path / "quarantine")
    assert guard.drain("conv-1") == heard
    assert guard.drain("conv-1") == []
    assert "~/projects/app/vendor/.git" in moved.describe("~/projects/app")


async def test_a_bare_repository_is_moved_out_too(tmp_path: Path):
    """Git finds a bare repository with no `.git` name when run inside it, and reads its
    `config` (`core.fsmonitor` runs a program), so it is the same plant."""
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    heard: list[Quarantined] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        (root / "docs").mkdir()
        _git(root / "docs", "init", "-q", "--bare", "store")
        await _until(lambda: heard)
    finally:
        await guard.stop()

    assert heard[0].rel == Path("docs/store")
    assert not (root / "docs" / "store").exists()
    assert (heard[0].kept_at / "HEAD").is_file()


async def test_the_checkouts_own_repository_is_left_alone(tmp_path: Path):
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        _git(root, "config", "core.hooksPath", ".githooks")
        _ = (root / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
        await asyncio.sleep(0.5)
    finally:
        await guard.stop()
    assert guard.drain("conv-1") == []
    assert (root / ".git" / "hooks" / "pre-commit").is_file()


async def test_unwatching_stops_the_watch(tmp_path: Path):
    root = tmp_path / "app"
    root.mkdir()
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    guard.watch("conv-1", [root])
    assert guard.watching("conv-1") == {root.resolve()}
    guard.unwatch("conv-1")
    assert guard.watching("conv-1") == frozenset()
    await guard.stop()
