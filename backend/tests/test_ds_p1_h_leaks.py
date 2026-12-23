"""Delegation bookkeeping releases what a failure, a restart or a deletion would strand."""

from __future__ import annotations

from typing import cast

import pytest
from fastapi import FastAPI
from pydantic_ai import DeferredToolRequests

from agent.parking import ParkedTurn
from agent.recompose import recompose
from harness.manifests._inbox_dispatch import INTERRUPTED, WAKE_KIND, InboxDispatcher
from routes.deps import OPERATOR_ID, app_state
from runs import Run, RunStream
from runs.stop import StopCause
from services.agents import builtin_roster
from services.subagent_store import SubagentStore
from services.subagents import SubagentLauncher, SubagentParent
from tests._helpers import client_app, patch_model_resolution, settle


def _dispatcher(app: FastAPI) -> InboxDispatcher:
    dispatcher = app_state(app).inbox_dispatcher
    assert isinstance(dispatcher, InboxDispatcher)
    return dispatcher


def _records(app: FastAPI) -> SubagentStore:
    records = cast(object, app.state.subagent_records)
    assert isinstance(records, SubagentStore)
    return records


async def _failing(*_args: object, **_kwargs: object) -> None:
    raise RuntimeError("the database is gone")


async def test_a_launch_that_fails_while_naming_releases_the_handle(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        launcher = app_state(app).capabilities.get(SubagentLauncher)

        async def launch():
            return await launcher.launch(
                OPERATOR_ID,
                builtin_roster()["worker"],
                "read it",
                handle="reader",
                parent=SubagentParent(conversation_id="parent-1"),
            )

        with monkeypatch.context() as broken:
            broken.setattr(SubagentStore, "callsigns_of", _failing)
            with pytest.raises(RuntimeError):
                _ = await launch()

        assert (await launch()).handle == "reader"
        await settle(app)


async def test_a_wake_that_cannot_reopen_its_agent_leaves_no_standing_entry(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        launcher = app_state(app).capabilities.get(SubagentLauncher)
        started = await launcher.launch(
            OPERATOR_ID,
            builtin_roster()["worker"],
            "read it",
            handle="reader",
            parent=SubagentParent(conversation_id="parent-1"),
        )
        await settle(app)
        records = _records(app)
        row = await records.by_child(started.conversation_id)
        assert row is not None and row.status in {"done", "failed", "blocked"}

        reopened: list[str] = []

        async def reopen(*_args: object, **_kwargs: object) -> None:
            reopened.append("tried")
            raise RuntimeError("the database is gone")

        monkeypatch.setattr(SubagentStore, "reopen", reopen)
        dispatcher = _dispatcher(app)
        inbox = app_state(app).runs.inbox(started.conversation_id, OPERATOR_ID)
        _ = inbox.enqueue("a command finished", source="system")
        await dispatcher.dispatch(OPERATOR_ID, started.conversation_id)

        assert reopened
        assert dispatcher.standing == {}
        after = await records.by_child(started.conversation_id)
        assert after is not None and after.status == row.status


async def test_a_restored_root_wake_is_told_a_shutdown_cut_it_off(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        state = app_state(app)
        thread = await state.conversations.create_conversation(OPERATOR_ID, title="restored")
        run = Run(
            id="parked-wake",
            kind=WAKE_KIND,
            owner_id=OPERATOR_ID,
            stream=RunStream(),
            conversation_id=thread,
        )
        parked = ParkedTurn(
            agent=None,
            message_history=[],
            requests=DeferredToolRequests(),
            conversation_id=thread,
        )
        assert await recompose(state.runs, run, parked)

        run.stop_cause = StopCause.shutdown
        _dispatcher(app).observed(run)

        queued = [m.text for m in state.runs.inbox(thread, OPERATOR_ID).messages]
        assert queued == [INTERRUPTED]
        await _dispatcher(app).settled(run, False)


async def test_a_deleted_tree_is_forgotten_by_the_dispatcher(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with client_app() as (client, app):
        state = app_state(app)
        thread = await state.conversations.create_conversation(OPERATOR_ID, title="stalled")
        dispatcher = _dispatcher(app)
        dispatcher.spend_budget(thread)
        _ = state.runs.inbox(thread, OPERATOR_ID).enqueue("a report", source="subagent")
        await dispatcher.dispatch(OPERATOR_ID, thread)
        assert dispatcher.stalled(thread)

        assert (await client.delete(f"/conversations/{thread}")).is_success

        assert not dispatcher.stalled(thread)
