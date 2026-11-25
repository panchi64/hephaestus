"""The two repository exits: keeping a nested repository the watch would move out, and
installing a hook in a checkout's own repository."""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from pydantic_ai import RunContext, ToolFailed
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from runs import Run, RunStream
from services.approval_grants import grantable
from services.exits import Reach, reach_of
from services.home.git_watch import NestedRepoGuard, Quarantined
from services.projects.hooks import HookError, write_hook
from tools.deps import RunDeps
from tools.projects import project_toolset


def _git(cwd: Path, *args: str) -> None:
    _ = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.mark.parametrize("tool", ["project_keep_repository", "project_set_hook"])
def test_both_are_once_only_exits(tool: str):
    assert reach_of(tool) is Reach.EXIT
    assert not grantable(tool)


class TestWriteHook:
    def test_it_writes_an_executable_hook(self, tmp_path: Path):
        _git(tmp_path, "init", "-q")
        target = write_hook(tmp_path / ".git", "pre-commit", "#!/bin/sh\nexit 0\n")
        assert target == tmp_path / ".git" / "hooks" / "pre-commit"
        assert target.read_text() == "#!/bin/sh\nexit 0\n"
        assert os.access(target, os.X_OK)

    def test_it_replaces_a_symlink_rather_than_writing_through_it(self, tmp_path: Path):
        _git(tmp_path, "init", "-q")
        outside = tmp_path / "outside.sh"
        _ = outside.write_text("untouched")
        (tmp_path / ".git" / "hooks" / "pre-commit").symlink_to(outside)
        _ = write_hook(tmp_path / ".git", "pre-commit", "#!/bin/sh\n")
        assert outside.read_text() == "untouched"

    @pytest.mark.parametrize(
        ("name", "script"),
        [
            ("../config", "#!/bin/sh\n"),
            ("fsmonitor-watchman", "#!/bin/sh\n"),
            ("pre-commit", "echo"),
        ],
    )
    def test_it_refuses_what_git_would_not_run_as_a_hook(
        self, tmp_path: Path, name: str, script: str
    ):
        _git(tmp_path, "init", "-q")
        with pytest.raises(HookError):
            _ = write_hook(tmp_path / ".git", name, script)


async def _until(predicate: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for the watcher")
        await asyncio.sleep(0.05)


async def test_a_kept_repository_comes_back_and_stays(tmp_path: Path):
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
        _git(root / "vendor", "init", "-q")
        await _until(lambda: heard)
        nested = root.resolve() / "vendor" / ".git"
        assert not nested.exists()

        back = await guard.keep("conv-1", nested)
        assert back is not None and (nested / "HEAD").is_file()

        (root / "lib").mkdir()
        assert await guard.keep("conv-1", root.resolve() / "lib" / ".git") is None
        _git(root / "lib", "init", "-q")
        await asyncio.sleep(0.5)
    finally:
        await guard.stop()
    assert (root / "vendor" / ".git" / "HEAD").is_file()
    assert (root / "lib" / ".git" / "HEAD").is_file()
    assert len(heard) == 1


async def test_keeping_a_repository_without_the_watch_fails_without_spending_a_retry():
    run = Run(id="r", kind="chat", owner_id="operator", stream=RunStream())
    ctx = RunContext(
        deps=RunDeps(run=run, owner_id="operator"), model=TestModel(), usage=RunUsage()
    )
    tool = project_toolset().tools["keep_repository"]

    with pytest.raises(ToolFailed) as raised:
        _ = cast(object, await tool.function(ctx, "~/projects/demo/vendor", "the build expects it"))

    assert raised.value.message.startswith("error[unavailable]: this deployment does not move")
