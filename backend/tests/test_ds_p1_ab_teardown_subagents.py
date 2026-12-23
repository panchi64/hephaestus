"""Deleting a thread stops everything below it, and nothing runs on it afterwards."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import cast

import pytest
from fastapi import FastAPI
from pydantic_ai import ModelResponse, TextPart
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

from harness.manifest import HarnessContext
from harness.manifests._inbox_dispatch import InboxDispatcher
from harness.manifests._subagent_wake import SubagentWake
from models.subagent import SubagentRecord
from routes.deps import OPERATOR_ID, app_state
from runs import Run, RunStatus, RunStream
from runs.stop import StopCause
from services.registry import ModelRegistry
from services.subagents import LaunchedSubagent, SubagentParent

from ._helpers import (
    client_app,
    patch_model_resolution,
    register_stub_provider,
    settle,
    stub_resolution,
)
from .test_subagents_launch import EXPLORER, launcher_of, records_of, settle_run

#: What a sub-agent's task says to make its model wait forever.
HOLD = "hold the line"


@pytest.fixture
def held_children(monkeypatch: pytest.MonkeyPatch) -> None:
    """A model that never answers a sub-agent told to ``HOLD`` and answers all else at once."""
    never = asyncio.Event()

    async def answer(messages: list[ModelMessage]) -> str:
        if HOLD in str(messages[0]):
            _ = await never.wait()
        return "ok"

    async def respond(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(content=await answer(messages))])

    async def stream(messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        yield await answer(messages)

    async def resolve(self: ModelRegistry, _role: str, **_kwargs: object):
        return await stub_resolution(self, FunctionModel(respond, stream_function=stream))

    register_stub_provider(monkeypatch)
    monkeypatch.setattr(ModelRegistry, "resolve_detailed", resolve)


def _wake(app: FastAPI) -> SubagentWake:
    wake = cast(object, app.state.subagent_wake)
    assert isinstance(wake, SubagentWake)
    return wake


def _run(app: FastAPI, run_id: str) -> Run:
    run = app_state(app).runs.get(run_id)
    assert run is not None
    return run


def _runs_on(app: FastAPI, thread: str) -> list[str]:
    return [run.kind for run in app_state(app).runs.list() if run.conversation_id == thread]


async def _root(app: FastAPI) -> str:
    return await app_state(app).conversations.create_conversation(OPERATOR_ID, title="root")


async def _spawn(app: FastAPI, parent: str, task: str, handle: str = "reader") -> LaunchedSubagent:
    return await launcher_of(app).launch(
        OPERATOR_ID, EXPLORER, task, handle=handle, parent=SubagentParent(conversation_id=parent)
    )


async def _spawn_held(app: FastAPI, parent: str, handle: str = "reader") -> LaunchedSubagent:
    child = await _spawn(app, parent, HOLD, handle)
    async with asyncio.timeout(10):
        while _run(app, child.run_id).status is not RunStatus.running:
            await asyncio.sleep(0.01)
    return child


@pytest.mark.usefixtures("held_children")
async def test_deleting_a_thread_with_a_running_agent_starts_nothing_on_it():
    async with client_app() as (client, app):
        root = await _root(app)
        child = await _spawn_held(app, root)

        assert (await client.delete(f"/conversations/{root}")).status_code == 204
        await settle(app)

        assert _run(app, child.run_id).stop_cause is StopCause.deleted
        assert _runs_on(app, root) == []
        assert not app_state(app).runs.inbox(root, OPERATOR_ID).messages


@pytest.mark.usefixtures("held_children")
async def test_deleting_a_thread_removes_its_agents_session_folders():
    async with client_app() as (client, app):
        root = await _root(app)
        child = await _spawn_held(app, root)
        scratch = app_state(app).scratch
        scratch.acquire(child.conversation_id).write_file("notes.md", b"kept by the agent")
        folder = scratch.path(child.conversation_id)
        assert folder.is_dir()

        assert (await client.delete(f"/conversations/{root}")).status_code == 204

        assert not folder.exists()


@pytest.mark.usefixtures("held_children")
async def test_a_report_still_on_its_way_starts_nothing_on_the_deleted_thread(
    monkeypatch: pytest.MonkeyPatch,
):
    async def slow_park(_ctx: HarnessContext, _row: SubagentRecord) -> str | None:
        await asyncio.sleep(0.2)
        return None

    monkeypatch.setattr("harness.manifests._subagent_wake.park_worktree", slow_park)
    async with client_app() as (client, app):
        root = await _root(app)
        child = await _spawn_held(app, root)
        _ = await app_state(app).runs.cancel(child.run_id, cause=StopCause.operator)
        await _run(app, child.run_id).wait()

        assert (await client.delete(f"/conversations/{root}")).status_code == 204
        await settle(app)

        assert _runs_on(app, root) == []
        assert not app_state(app).runs.inbox(root, OPERATOR_ID).messages


@pytest.mark.usefixtures("held_children")
async def test_a_message_waiting_for_an_agent_opens_no_turn_as_its_thread_goes():
    async with client_app() as (client, app):
        root = await _root(app)
        child = await _spawn_held(app, root)
        _ = app_state(app).runs.inbox(child.conversation_id, OPERATOR_ID).enqueue("and then?")

        assert (await client.delete(f"/conversations/{root}")).status_code == 204
        await settle(app)

        assert _runs_on(app, child.conversation_id) == [_run(app, child.run_id).kind]


async def test_deleting_a_thread_stops_the_operators_chat_in_a_finished_agent(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch, output_text="ok")
    async with client_app() as (client, app):
        root = await _root(app)
        child = await _spawn(app, root, "look around")
        await settle_run(app, child.run_id)
        await settle(app)

        async def talk(_run: Run) -> None:
            _ = await asyncio.Event().wait()

        chat = app_state(app).runs.submit(
            kind="chat",
            owner_id=OPERATOR_ID,
            orchestrator=talk,
            conversation_id=child.conversation_id,
        )
        await asyncio.sleep(0)

        assert (await client.delete(f"/conversations/{root}")).status_code == 204

        assert chat.status is RunStatus.cancelled
        assert chat.stop_cause is StopCause.deleted
        await settle(app)


def _ended(thread: str, run_id: str, status: RunStatus = RunStatus.done) -> Run:
    run = Run(
        id=run_id, kind="wake", owner_id=OPERATOR_ID, stream=RunStream(), conversation_id=thread
    )
    run.status = status
    return run


@pytest.mark.parametrize("fault", ["lookup raises", "no row", "report turn raises"])
async def test_a_limits_outcome_never_judges_a_later_turn(
    monkeypatch: pytest.MonkeyPatch, fault: str
):
    patch_model_resolution(monkeypatch, output_text="ok")
    async with client_app() as (_client, app):
        root = await _root(app)
        child = await _spawn(app, root, "look around")
        await settle_run(app, child.run_id)
        await settle(app)
        thread, wake, records = child.conversation_id, _wake(app), records_of(app)

        async def report_turn(*_args: object) -> bool:
            if fault == "report turn raises":
                raise RuntimeError("database is locked")
            return True

        async def no_dispatch(*_args: object) -> None:
            return None

        dispatcher = app_state(app).inbox_dispatcher
        assert isinstance(dispatcher, InboxDispatcher)
        monkeypatch.setattr(dispatcher, "open_report_turn", report_turn)
        monkeypatch.setattr(dispatcher, "dispatch", no_dispatch)
        cut = _ended(thread, "cut", RunStatus.blocked)
        cut.stop_cause = StopCause.time_limit
        await wake.settled(cut, False)

        if fault != "report turn raises":

            async def broken(_thread: str) -> SubagentRecord | None:
                if fault == "lookup raises":
                    raise RuntimeError("database is locked")
                return None

            with monkeypatch.context() as patch:
                patch.setattr(records, "by_child", broken)
                await wake.settled(_ended(thread, "report-turn"), False)

        await wake.settled(_ended(thread, "later"), False)

        [report] = app_state(app).runs.inbox(root, OPERATOR_ID).messages
        assert "it ended without reporting" in report.text
        assert "stopped after going quiet too long" not in report.text
