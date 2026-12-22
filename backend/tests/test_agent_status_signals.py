"""What an agent is told about others' statuses, and what its brief says about its own reach."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import cast
from uuid import uuid4

import pytest
from fastapi import FastAPI
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from routes.deps import app_state
from runs import Run, RunStatus, RunStream
from services.agents import AgentDefinition
from services.agents.thread import as_thread
from services.conversations import ConversationBinding
from services.subagents import SubagentView
from tools.delegation import add_delegation_tools
from tools.deps import RunDeps

from ._helpers import client_app
from .test_subagents_launch import launcher_of, records_of


def _agent(*, permission_ceiling: str | None = None, can_delegate: bool = False) -> AgentDefinition:
    return AgentDefinition(
        name="a",
        description="An agent.",
        permission_ceiling=permission_ceiling,
        can_delegate=can_delegate,
    )


async def _brief(agent: AgentDefinition, workspace_key: str) -> str:
    binding = ConversationBinding(spawned=True, workspace_key=workspace_key)
    (provider,) = as_thread(agent, binding).instructions
    return await provider(None)


@pytest.mark.parametrize("workspace_key", ["", "root", "root/s-1"])
async def test_a_read_only_agent_is_never_told_it_changes_files(workspace_key: str):
    writes = await _brief(_agent(), workspace_key)
    reads = await _brief(_agent(permission_ceiling="plan"), workspace_key)

    assert reads != writes
    for claim in ("What you change", "you may write", "Edit, run and check"):
        assert claim not in reads


async def test_a_read_only_agent_sharing_files_is_told_they_are_live():
    brief = await _brief(_agent(permission_ceiling="plan"), "root")
    assert "live files" in brief and "mid-change" in brief


async def test_only_an_agent_that_may_delegate_is_told_how_to_wait():
    wait = "end your turn without filing a report"
    assert wait in await _brief(_agent(can_delegate=True), "root")
    assert wait not in await _brief(_agent(), "root")


def _list_tool(app: FastAPI, conversation_id: str) -> Callable[..., Awaitable[dict[str, object]]]:
    toolset = FunctionToolset[RunDeps]()
    add_delegation_tools(toolset)
    function = cast(Callable[..., Awaitable[dict[str, object]]], toolset.tools["list"].function)
    run = Run(id="r", kind="chat", owner_id="operator", stream=RunStream())
    deps = RunDeps(
        run=run,
        owner_id="operator",
        caps=app_state(app).capabilities,
        conversation_id=conversation_id,
    )
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())

    async def call(*args: object) -> dict[str, object]:
        return await function(ctx, *args)

    return call


async def _child(app: FastAPI, parent: str, child: str) -> str:
    subagent_id = f"s-{uuid4().hex}"
    await records_of(app).record(
        subagent_id=subagent_id,
        owner_id="operator",
        parent_conversation_id=parent,
        root_conversation_id=parent,
        depth=1,
        child_conversation_id=child,
        run_id=f"run-{uuid4().hex}",
        parent_run_id=None,
        spec_name="explorer",
        handle="reader",
        task="look",
        workspace_policy="shared",
        workspace_key=parent,
        delegation_id=None,
    )
    return subagent_id


async def test_a_run_waiting_for_a_slot_reads_as_queued():
    async with client_app() as (_client, app):
        parent, child = f"p-{uuid4().hex}", f"c-{uuid4().hex}"
        _ = await _child(app, parent, child)
        release = asyncio.Event()

        async def hold(_run: Run) -> None:
            _ = await release.wait()

        run = app_state(app).runs.submit(
            kind="probe", owner_id="operator", orchestrator=hold, conversation_id=child
        )
        await asyncio.sleep(0.05)
        run.status = RunStatus.queued

        (view,) = await launcher_of(app).tree("operator", parent)
        listed = await _list_tool(app, parent)()

        assert view.status == "queued"
        (row,) = cast(list[dict[str, object]], listed["agents"])
        assert "free slot" in str(row["detail"])
        run.status = RunStatus.running
        release.set()
        await run.wait()


async def test_a_stopped_agent_is_listed_with_how_to_continue_it():
    async with client_app() as (_client, app):
        parent = f"p-{uuid4().hex}"
        subagent_id = await _child(app, parent, f"c-{uuid4().hex}")
        await records_of(app).settle(subagent_id, status="stopped", summary="half")

        out = await _list_tool(app, parent)("reader")

        assert "partial" in str(out["detail"]) and "agents_message" in str(out["detail"])


async def test_replaced_reports_are_read_back_shortened_newest_first(
    monkeypatch: pytest.MonkeyPatch,
):
    async with client_app() as (_client, app):
        parent = f"p-{uuid4().hex}"
        subagent_id = await _child(app, parent, f"c-{uuid4().hex}")
        await records_of(app).settle(subagent_id, status="done", summary="newest")
        launcher = launcher_of(app)
        plain = await launcher.read("operator", parent, "reader")

        async def read(_owner: str, _conversation: str, _handle: str) -> SubagentView:
            return replace(plain, earlier_reports=("A" * 5_000, "oldest"))

        monkeypatch.setattr(launcher, "read", read)
        out = await _list_tool(app, parent)("reader")

        newer, older = cast(list[str], out["earlier_reports"])
        assert "characters omitted" in newer and len(newer) < 2_500
        assert "oldest" in older
        assert "newest" in str(out["report"])
