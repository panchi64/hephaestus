"""A workspace's command baseline is dropped once nothing will be read against it."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import cast

import pytest
from pydantic_ai import ModelRetry, RunContext, ToolReturn
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pydantic_ai.workspaces import LocalWorkspaceBackend, Workspace

from core.container import ServiceContainer
from routes.deps import OPERATOR_ID, app_state
from runs import Run, RunStream
from services.home.backend import Mount
from services.home.checkpoints import Checkpoints
from services.home.command_changes import Baseline, CommandBaselines
from services.home.paths import SESSION
from services.home.table import RunHome
from tools import RunDeps
from tools import shell as shell_module
from tools.shell import ENDED_WITHOUT_OUTPUT, ShellCategory

from ._helpers import client_app


async def _call(
    shell: ShellCategory, ctx: RunContext[RunDeps], name: str, args: dict[str, object]
) -> str:
    tools = await shell.get_tools(ctx)
    return str(await shell.call_tool(name, args, ctx, tools[name]))


async def _start(shell: ShellCategory, ctx: RunContext[RunDeps], command: str) -> str:
    started = await _call(shell, ctx, "start_command", {"command": command})
    found = re.search(r"[0-9a-f]{32}", started)
    assert found is not None
    return found.group(0)


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The folder commands run in, with the shell taking this machine for the VM."""

    def anywhere(_ctx: RunContext[RunDeps]) -> bool:
        return True

    monkeypatch.setattr(shell_module, "in_vm", anywhere)
    folder = tmp_path / "session"
    folder.mkdir()
    return folder


def _context(folder: Path, baselines: CommandBaselines) -> RunContext[RunDeps]:
    caps = ServiceContainer()
    caps.add(Checkpoints(folder.parent / "store"))
    caps.add(baselines)
    run = Run(id="run-1", kind="chat", owner_id="operator", stream=RunStream())
    deps = RunDeps(run=run, owner_id="operator", caps=caps, conversation_id="conv-1")
    deps.home = RunHome(
        mounts=(Mount(place=SESSION, root=folder, writable=True),), default=SESSION, key="k"
    )
    return RunContext(
        deps=deps,
        workspace=Workspace(LocalWorkspaceBackend(folder)),
        model=TestModel(),
        usage=RunUsage(),
        run_id="r1",
    )


async def test_what_a_command_changed_shows_though_its_job_folder_is_gone(session: Path):
    baselines = CommandBaselines()
    ctx = _context(session, baselines)
    shell = ShellCategory()
    command_id = await _start(shell, ctx, "echo one > one.txt")
    written = session / "one.txt"
    async with asyncio.timeout(10):
        while not written.exists() or not written.read_text():
            await asyncio.sleep(0.01)
    (job,) = session.rglob(command_id)
    _ = job.rename(session.parent / "gone")

    tools = await shell.get_tools(ctx)
    result = await shell.call_tool(
        "stop_command", {"command_id": command_id}, ctx, tools["stop_command"]
    )

    assert isinstance(result, ToolReturn)
    assert ENDED_WITHOUT_OUTPUT in str(result.return_value)
    assert "one.txt" in str(cast(object, result.metadata))
    assert baselines.get(ctx.deps.workspace_key) is None


async def test_the_baseline_goes_with_the_last_background_command(session: Path):
    baselines = CommandBaselines()
    ctx = _context(session, baselines)
    deps = ctx.deps
    shell = ShellCategory()
    first = await _start(shell, ctx, "echo one > one.txt")
    second = await _start(shell, ctx, "sleep 30")

    checked = ""
    for _ in range(100):
        checked = await _call(shell, ctx, "check_command", {"command_id": first})
        if "[status: finished]" in checked:
            break
    assert "[status: finished]" in checked
    assert baselines.get(deps.workspace_key) is not None

    _ = await _call(shell, ctx, "stop_command", {"command_id": second})

    assert baselines.get(deps.workspace_key) is None

    # As a stop cut off before it returned leaves it: the job is gone, its end unread.
    baselines.starting(deps.workspace_key)
    baselines.set(deps.workspace_key, Baseline({}, 0))
    baselines.started(deps.workspace_key, second)
    with pytest.raises(ModelRetry, match="no background command has the ID"):
        _ = await _call(shell, ctx, "stop_command", {"command_id": "f" * 32})
    assert baselines.get(deps.workspace_key) is not None

    stopped = await _call(shell, ctx, "stop_command", {"command_id": second})

    assert ENDED_WITHOUT_OUTPUT in stopped
    assert baselines.get(deps.workspace_key) is None


async def test_deleting_a_thread_drops_the_baselines_of_its_workspaces():
    async with client_app() as (client, app):
        conversations = app_state(app).conversations
        doomed = await conversations.create_conversation(OPERATOR_ID)
        kept = await conversations.create_conversation(OPERATOR_ID)
        baselines = app_state(app).capabilities.get(CommandBaselines)
        for key in (doomed, f"{doomed}/w1", kept):
            baselines.set(key, Baseline({}, 0))

        response = await client.delete(f"/conversations/{doomed}")

        assert response.is_success, response.text
        assert baselines.get(doomed) is None
        assert baselines.get(f"{doomed}/w1") is None
        assert baselines.get(kept) is not None


async def test_deleting_a_thread_forgets_a_command_that_never_had_a_baseline():
    async with client_app() as (client, app):
        doomed = await app_state(app).conversations.create_conversation(OPERATOR_ID)
        baselines = app_state(app).capabilities.get(CommandBaselines)
        baselines.starting(doomed)
        baselines.started(doomed, "unread")

        assert (await client.delete(f"/conversations/{doomed}")).is_success

        # Were the unread command still noted, reading another's end would keep the baseline.
        baselines.set(doomed, Baseline({}, 0))
        baselines.ended(doomed, "another")
        assert baselines.get(doomed) is None
