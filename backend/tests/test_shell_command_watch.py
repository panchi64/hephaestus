"""The shell hands each background command to the watch, and takes it back when the agent
has seen it end or stopped it."""

from __future__ import annotations

import asyncio
import inspect
import re
from pathlib import Path

import pydantic_ai_harness.shell._toolset as harness_shell
import pytest
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pydantic_ai.workspaces import Workspace

from core.container import ServiceContainer
from runs import Run, RunStream
from services.home.backend import Mount
from services.home.paths import HOME, SESSION
from services.home.table import RunHome
from services.vm.command_watch import CommandWatch
from tools import RunDeps
from tools import shell as shell_module
from tools.shell import ShellCategory

from .shell_support import HostHomeWorkspace, described_wait


def test_the_harness_still_words_its_results_as_the_watch_reads_them():
    started = inspect.getsource(harness_shell.ShellToolset.start_command)
    checked = inspect.getsource(harness_shell.ShellToolset.check_command)
    assert r"\nID: {command_id}" in started
    assert """f'[status: {"running" if running else "finished"}]'""" in checked


class _Shell:
    """One thread's shell over a session folder on the host, with a watch that records."""

    def __init__(self, tmp_path: Path, *, conversation_id: str | None = "c1") -> None:
        self.said: list[str] = []

        async def announce(owner_id: str, conversation_id: str, text: str, *, wake: bool) -> None:
            del owner_id, conversation_id, wake
            self.said.append(text)

        self.watch: CommandWatch = CommandWatch(announce)
        session = tmp_path / "session"
        session.mkdir()
        home = RunHome(mounts=(Mount(SESSION, session, writable=True),), default=SESSION, key="k")
        caps = ServiceContainer()
        caps.add(self.watch)
        run = Run(id="run-1", kind="chat", owner_id="operator", stream=RunStream())
        deps = RunDeps(run=run, owner_id="operator", caps=caps, conversation_id=conversation_id)
        deps.home = home
        self.ctx: RunContext[RunDeps] = RunContext(
            deps=deps,
            workspace=Workspace(HostHomeWorkspace(home, tmp_path)),
            model=TestModel(),
            usage=RunUsage(),
            run_id="r1",
        )
        self.toolset: ShellCategory = ShellCategory()

    async def call(self, name: str, args: dict[str, object]) -> str:
        tools = await self.toolset.get_tools(self.ctx)
        return str(await self.toolset.call_tool(name, args, self.ctx, tools[name]))

    async def start(self, command: str) -> str:
        found = re.search(r"ID: (\w+)", await self.call("start_command", {"command": command}))
        assert found is not None
        return found.group(1)

    async def announced(self) -> list[str]:
        """What the watch says, given time for a finished command to publish."""
        for _ in range(100):
            await self.watch.sweep()
            if self.said:
                break
            await asyncio.sleep(0.02)
        return self.said


@pytest.fixture
def vm(monkeypatch: pytest.MonkeyPatch) -> None:
    def anywhere(_ctx: RunContext[RunDeps]) -> bool:
        return True

    monkeypatch.setattr(shell_module, "in_vm", anywhere)


@pytest.mark.usefixtures("vm")
async def test_a_started_command_is_announced_when_it_ends(tmp_path: Path):
    shell = _Shell(tmp_path)

    command_id = await shell.start("exit 5")

    [text] = await shell.announced()
    assert command_id in text and "exit code 5" in text


@pytest.mark.usefixtures("vm")
async def test_a_check_that_saw_the_end_cancels_the_notice(tmp_path: Path):
    shell = _Shell(tmp_path)
    command_id = await shell.start("true")

    for _ in range(100):
        out = await shell.call("check_command", {"command_id": command_id})
        if "[status: finished]" in out:
            break
        await asyncio.sleep(0.02)

    await shell.watch.sweep()
    assert shell.said == []


@pytest.mark.usefixtures("vm")
@pytest.mark.parametrize("tool", ["check_command", "stop_command"])
async def test_another_thread_seeing_the_end_leaves_the_notice(tmp_path: Path, tool: str):
    shell = _Shell(tmp_path)
    command_id = await shell.start("true" if tool == "check_command" else "sleep 30")
    shell.ctx.deps.conversation_id = "c2"

    for _ in range(100):
        out = await shell.call(tool, {"command_id": command_id})
        if tool == "stop_command" or "[status: finished]" in out:
            break
        await asyncio.sleep(0.02)

    [text] = await shell.announced()
    assert ("stopped by another agent" in text) == (tool == "stop_command")


@pytest.mark.usefixtures("vm")
async def test_a_check_of_a_running_command_keeps_the_notice(tmp_path: Path):
    shell = _Shell(tmp_path)
    gate = tmp_path / "go"
    command_id = await shell.start("while [ ! -e /home/agent/go ]; do sleep 0.02; done")
    assert "[status: running]" in await shell.call("check_command", {"command_id": command_id})

    gate.touch()

    assert len(await shell.announced()) == 1


@pytest.mark.usefixtures("vm")
async def test_a_command_printing_a_finished_line_is_still_running(tmp_path: Path):
    shell = _Shell(tmp_path)
    command_id = await shell.start(
        "echo '[status: finished]'; while [ ! -e /home/agent/go ]; do sleep 0.02; done"
    )
    _ = await shell.call("check_command", {"command_id": command_id})

    (tmp_path / "go").touch()

    assert len(await shell.announced()) == 1


@pytest.mark.usefixtures("vm")
async def test_a_stopped_command_is_not_announced(tmp_path: Path):
    shell = _Shell(tmp_path)
    command_id = await shell.start("sleep 30")

    _ = await shell.call("stop_command", {"command_id": command_id})

    await shell.watch.sweep()
    assert shell.said == []


@pytest.mark.usefixtures("vm")
@pytest.mark.parametrize("tool", ["check_command", "stop_command"])
async def test_a_command_whose_job_folder_is_gone_is_not_announced(tmp_path: Path, tool: str):
    shell = _Shell(tmp_path)
    command_id = await shell.start("sleep 30")
    held = shell.watch.hold(shell.ctx.deps.workspace_key, command_id)
    assert held is not None
    # What a stop that was cut off before it returned leaves: no folder, and the watch kept.
    _ = await shell.call("stop_command", {"command_id": command_id})
    shell.watch.watch(
        owner_id=held.owner_id,
        conversation_id=held.conversation_id,
        key=held.key,
        root=held.root,
        folder=held.folder,
        command_id=command_id,
        command=held.command,
    )

    with pytest.raises(ModelRetry, match="no background command has the ID"):
        _ = await shell.call(tool, {"command_id": command_id})

    assert shell.watch.hold(held.key, command_id) is None


@pytest.mark.usefixtures("vm")
@pytest.mark.parametrize(
    ("after", "text"),
    [("", None), ("; echo ready; sleep 30", "ready"), ("; exit 1", "ready")],
    ids=["end", "line", "end-without-the-line"],
)
async def test_the_waits_the_agent_is_told_to_make_end(
    tmp_path: Path, after: str, text: str | None
):
    shell = _Shell(tmp_path)
    command_id = await shell.start(f"while [ ! -e /home/agent/go ]; do sleep 0.02; done{after}")
    wait = described_wait(command_id, text).replace("~", HOME)

    waiting = asyncio.create_task(shell.call("run_command", {"command": wait, "timeout": 20}))
    done, _ = await asyncio.wait({waiting}, timeout=0.5)
    assert not done

    (tmp_path / "go").touch()
    assert "[exit code: 0]" in await waiting
    _ = await shell.call("stop_command", {"command_id": command_id})


@pytest.mark.usefixtures("vm")
@pytest.mark.parametrize("text", [None, "ready"])
async def test_a_wait_ends_when_another_agent_stops_the_command(tmp_path: Path, text: str | None):
    shell = _Shell(tmp_path)
    command_id = await shell.start("sleep 30")
    _ = await shell.call("stop_command", {"command_id": command_id})

    wait = described_wait(command_id, text).replace("~", HOME)
    assert "[exit code: 0]" in await shell.call("run_command", {"command": wait, "timeout": 20})


@pytest.mark.usefixtures("vm")
async def test_a_run_with_no_thread_watches_nothing(tmp_path: Path):
    shell = _Shell(tmp_path, conversation_id=None)

    _ = await shell.start("true")
    await asyncio.sleep(0.3)
    await shell.watch.sweep()

    assert shell.said == []
