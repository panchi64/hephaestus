"""The shell category: a command runs without asking, inside the VM, and what the egress
gate stopped meanwhile is appended to its result."""

from __future__ import annotations

from pathlib import Path
from typing import override

from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pydantic_ai.workspaces import LocalWorkspaceBackend, Workspace

from core.container import ServiceContainer
from runs import Run, RunStream
from services.vm.egress import EgressGate, Stopped, UploadGrants
from tools import RunDeps
from tools.shell import ShellCategory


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


async def test_a_command_runs_without_asking(tmp_path: Path):
    out = await _call(
        ShellCategory(), _ctx(_deps(), tmp_path), "run_command", {"command": "echo hi"}
    )
    assert "hi" in str(out)


class _StoppedGate(EgressGate):
    """A gate that stopped one upload for every machine."""

    @override
    def drain(self, key: str) -> list[Stopped]:
        return [Stopped("POST https://example.com/x", "it sends data", "example.com")]


async def test_what_the_egress_gate_stopped_follows_the_result(tmp_path: Path):
    caps = ServiceContainer()
    caps.add(_StoppedGate(UploadGrants()), as_type=EgressGate)
    out = await _call(
        ShellCategory(), _ctx(_deps(caps), tmp_path), "run_command", {"command": "true"}
    )
    assert "Stopped POST https://example.com/x" in str(out)
