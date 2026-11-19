"""The shell category: a command runs without asking, inside the VM, and what the egress
gate stopped meanwhile is appended to its result."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import cast, override

import pytest
from pydantic_ai import RunContext, ToolFailed, ToolReturn
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pydantic_ai.workspaces import LocalWorkspaceBackend, Workspace

from core.container import ServiceContainer
from runs import Run, RunStream
from services.conversation_view import FILE_DIFF_KEY
from services.home.backend import Mount
from services.home.checkpoints import Checkpoints
from services.home.command_changes import CommandBaselines
from services.home.paths import SESSION
from services.home.reads import FileReads, content_hash
from services.home.table import RunHome
from services.vm.egress import EgressGate, Stopped, UploadGrants
from services.vm.guest_writes import GuestWrites
from services.vm.spec import Bind
from tools import RunDeps
from tools import shell as shell_module
from tools.shell import ShellCategory
from tools.workspace import NOT_IN_VM

from .vm_support import watched


def _deps(caps: ServiceContainer | None = None) -> RunDeps:
    run = Run(id="run-1", kind="chat", owner_id="operator", stream=RunStream())
    return RunDeps(
        run=run, owner_id="operator", caps=caps or ServiceContainer(), conversation_id="conv-1"
    )


def _ctx(deps: RunDeps, root: Path) -> RunContext[RunDeps]:
    return RunContext(
        deps=deps,
        workspace=Workspace(LocalWorkspaceBackend(root)),
        model=TestModel(),
        usage=RunUsage(),
        run_id="r1",
    )


async def _call(
    toolset: ShellCategory, ctx: RunContext[RunDeps], name: str, args: dict[str, object]
) -> object:
    tools = await toolset.get_tools(ctx)
    return await toolset.call_tool(name, args, ctx, tools[name])


@pytest.fixture
def vm(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a local workspace stand in for the conversation's VM."""

    def anywhere(_ctx: RunContext[RunDeps]) -> bool:
        return True

    monkeypatch.setattr(shell_module, "in_vm", anywhere)


@pytest.mark.usefixtures("vm")
async def test_a_command_runs_without_asking(tmp_path: Path):
    out = await _call(
        ShellCategory(), _ctx(_deps(), tmp_path), "run_command", {"command": "echo ran-it"}
    )
    assert "ran-it" in str(out)


async def test_a_command_that_would_not_run_in_the_vm_is_refused(tmp_path: Path):
    marker = tmp_path / "ran"
    with pytest.raises(ToolFailed) as failure:
        _ = await _call(
            ShellCategory(), _ctx(_deps(), tmp_path), "run_command", {"command": f"touch {marker}"}
        )
    assert failure.value.message == NOT_IN_VM
    assert not marker.exists()


def _watched(tmp_path: Path) -> tuple[RunDeps, Path, FileReads]:
    """A run whose home is one writable session folder, with the snapshot store."""
    folder = tmp_path / "session"
    folder.mkdir()
    reads = FileReads()
    caps = ServiceContainer()
    caps.add(Checkpoints(tmp_path / "store"))
    caps.add(CommandBaselines())
    caps.add(reads)
    deps = _deps(caps)
    deps.home = RunHome(
        mounts=(Mount(place=SESSION, root=folder, writable=True),), default=SESSION, key="k"
    )
    return deps, folder, reads


@pytest.mark.usefixtures("vm")
async def test_a_commands_file_changes_ride_its_result_as_one_patch(tmp_path: Path):
    deps, folder, _ = _watched(tmp_path)
    _ = (folder / "keep.txt").write_text("one\n")
    _ = (folder / "gone.txt").write_text("bye\n")
    command = "printf 'one\\ntwo\\n' > keep.txt && rm gone.txt && echo hi > new.txt"

    out = await _call(ShellCategory(), _ctx(deps, folder), "run_command", {"command": command})

    assert isinstance(out, ToolReturn)
    diff = cast(dict[str, str], out.metadata)[FILE_DIFF_KEY]
    assert "diff --git a/session/keep.txt b/session/keep.txt" in diff and "+two" in diff
    assert "+++ /dev/null" in diff and "-bye" in diff
    assert "--- /dev/null" in diff and "+hi" in diff


@pytest.mark.usefixtures("vm")
async def test_the_operators_edit_during_a_command_is_not_the_commands(tmp_path: Path):
    deps, folder, reads = _watched(tmp_path)
    writes = GuestWrites()
    deps.caps.add(writes)
    guest = await watched(writes, "k", (Bind(str(folder), "/home/agent/session", False),))
    _ = (folder / "theirs.txt").write_text("one\n")
    reads.saw(
        "conv-1",
        folder,
        "theirs.txt",
        "/home/agent/session/theirs.txt",
        content_hash(b"one\n"),
        seq=writes.seq(),
    )

    async def meanwhile() -> None:
        await asyncio.sleep(0.2)
        _ = (folder / "theirs.txt").write_text("the operator's\n")
        # What the machine's watch reports for the command's own write.
        guest.wrote("/home/agent/session/mine.txt")

    side = asyncio.create_task(meanwhile())
    out = await _call(
        ShellCategory(),
        _ctx(deps, folder),
        "run_command",
        {"command": "sleep 0.5 && echo hi > mine.txt"},
    )
    await side

    assert isinstance(out, ToolReturn)
    diff = cast(dict[str, str], out.metadata)[FILE_DIFF_KEY]
    assert "mine.txt" in diff and "theirs.txt" not in diff
    notice = await reads.outside_changes_notice("conv-1", writes)
    assert notice is not None and notice.startswith("The operator changed")
    assert "theirs.txt" in notice


@pytest.mark.usefixtures("vm")
async def test_a_command_that_changes_nothing_carries_no_patch(tmp_path: Path):
    deps, folder, _ = _watched(tmp_path)

    out = await _call(ShellCategory(), _ctx(deps, folder), "run_command", {"command": "true"})

    assert not isinstance(out, ToolReturn)


@pytest.mark.usefixtures("vm")
async def test_a_file_a_command_rewrote_is_read_again_before_an_edit(tmp_path: Path):
    deps, folder, reads = _watched(tmp_path)
    target = folder / "a.txt"
    _ = target.write_text("one\n")
    reads.saw("conv-1", folder, "a.txt", "/home/agent/session/a.txt", content_hash(b"one\n"))

    _ = await _call(
        ShellCategory(), _ctx(deps, folder), "run_command", {"command": "echo two > a.txt"}
    )

    seen = reads.last("conv-1", target)
    assert seen is not None and seen.stale
    assert await reads.outside_changes_notice("conv-1") is None


@pytest.mark.usefixtures("vm")
async def test_a_background_commands_changes_show_on_the_check_that_finds_them(tmp_path: Path):
    deps, folder, _ = _watched(tmp_path)
    shell, ctx = ShellCategory(), _ctx(deps, folder)
    started = await _call(shell, ctx, "start_command", {"command": "echo made > bg.txt"})
    command_id = re.search(r"[0-9a-f]{6,}", str(started))
    assert command_id is not None
    for _ in range(50):
        if (folder / "bg.txt").exists():
            break
        await asyncio.sleep(0.02)

    checked = await _call(shell, ctx, "check_command", {"command_id": command_id.group(0)})

    assert isinstance(checked, ToolReturn)
    assert "+made" in cast(dict[str, str], checked.metadata)[FILE_DIFF_KEY]


class _StoppedGate(EgressGate):
    """A gate that stopped one upload for every machine."""

    @override
    def drain(self, key: str) -> list[Stopped]:
        return [Stopped("POST https://example.com/x", "it sends data", "example.com")]


@pytest.mark.usefixtures("vm")
async def test_what_the_egress_gate_stopped_follows_the_result(tmp_path: Path):
    caps = ServiceContainer()
    caps.add(_StoppedGate(UploadGrants()), as_type=EgressGate)
    out = await _call(
        ShellCategory(), _ctx(_deps(caps), tmp_path), "run_command", {"command": "true"}
    )
    assert "Stopped POST https://example.com/x" in str(out)
