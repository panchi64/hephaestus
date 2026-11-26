"""The shell keeps its working directory and background jobs in the conversation's session
folder, never in the operator's project."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pydantic_ai.workspaces import Workspace
from pydantic_ai_harness.shell import ShellToolset

from core.container import ServiceContainer
from runs import Run, RunStream
from services.home.backend import Mount
from services.home.paths import SESSION, Place
from services.home.table import RunHome
from tools import RunDeps
from tools.shell import SHELL_STATE, ShellCategory

from .shell_support import HostHomeWorkspace

_PROJECT = Place("projects", "demo")


def _ctx(tmp_path: Path, default: Place) -> tuple[RunContext[RunDeps], Path, Path]:
    session = tmp_path / "session"
    project = tmp_path / "projects" / "demo"
    (project / "src").mkdir(parents=True)
    session.mkdir()
    home = RunHome(
        mounts=(
            Mount(SESSION, session, writable=True),
            Mount(_PROJECT, project, writable=True, project_id="p1"),
        ),
        default=default,
        key="k",
    )
    run = Run(id="run-1", kind="chat", owner_id="operator", stream=RunStream())
    deps = RunDeps(run=run, owner_id="operator", caps=ServiceContainer(), conversation_id="c1")
    deps.home = home
    ctx = RunContext(
        deps=deps,
        workspace=Workspace(HostHomeWorkspace(home, tmp_path)),
        model=TestModel(),
        usage=RunUsage(),
        run_id="r1",
    )
    return ctx, session, project


async def _run(ctx: RunContext[RunDeps], command: str) -> str:
    toolset = await ShellCategory().for_run(ctx)
    tools = await toolset.get_tools(ctx)
    out = cast(
        object,
        await toolset.call_tool("run_command", {"command": command}, ctx, tools["run_command"]),
    )
    return str(out)


def test_the_harness_still_has_the_hook_the_shell_overrides():
    # A rename in the harness would silently put the state back in the project.
    assert "_jobs_base" in vars(ShellToolset)
    assert "_jobs_base" in vars(ShellCategory)


async def test_a_command_in_a_project_leaves_nothing_in_it(tmp_path: Path):
    ctx, session, project = _ctx(tmp_path, _PROJECT)

    _ = await _run(ctx, "cd src")
    out = await _run(ctx, "pwd")

    assert "/home/agent/projects/demo/src" in out
    assert sorted(p.name for p in project.iterdir()) == ["src"]
    assert (session / ".pydantic-ai-harness" / "shell" / "run-state").is_dir()


async def test_a_run_makes_its_state_folder_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ctx, _, _ = _ctx(tmp_path, _PROJECT)
    made: list[str] = []
    make_dir = Workspace.make_dir

    async def counted(self: Workspace, path: str) -> None:
        made.append(path)
        await make_dir(self, path)

    monkeypatch.setattr(Workspace, "make_dir", counted)
    toolset = await ShellCategory().for_run(ctx)
    tools = await toolset.get_tools(ctx)

    for command in ("cd src", "pwd"):
        _ = cast(
            object,
            await toolset.call_tool("run_command", {"command": command}, ctx, tools["run_command"]),
        )

    assert made.count(SHELL_STATE) == 1


async def test_a_background_command_keeps_its_log_in_the_session(tmp_path: Path):
    ctx, session, project = _ctx(tmp_path, _PROJECT)
    toolset = await ShellCategory().for_run(ctx)
    tools = await toolset.get_tools(ctx)

    started = cast(
        object,
        await toolset.call_tool(
            "start_command", {"command": "echo from-the-job"}, ctx, tools["start_command"]
        ),
    )

    assert sorted(p.name for p in project.iterdir()) == ["src"]
    jobs = session / ".pydantic-ai-harness" / "shell"
    assert any(p.is_dir() and p.name != "run-state" for p in jobs.iterdir()), started


async def test_a_session_conversation_keeps_its_state_in_the_session(tmp_path: Path):
    ctx, session, _ = _ctx(tmp_path, SESSION)

    _ = await _run(ctx, "mkdir -p work && cd work")
    out = await _run(ctx, "pwd")

    assert "/home/agent/session/work" in out
    assert (session / ".pydantic-ai-harness" / "shell").is_dir()
