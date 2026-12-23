"""A delegation tree's unattended-turn budget counts every wake, however its wakes overlap."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI, HTTPException

from harness.manifests._inbox_dispatch import WAKE_CHAIN_LIMIT, InboxDispatcher
from harness.turns import UnattendedTurns
from routes.chat.schemas import ChatCreated
from routes.chat.thread_composer import ThreadComposer, ThreadTurn
from routes.deps import OPERATOR_ID, app_state
from runs import Run, RunStream
from services.agents import builtin_roster
from services.subagents import SubagentParent
from tests._helpers import client_app, patch_model_resolution, settle
from tests.test_subagents_launch import launcher_of


def _dispatcher(app: FastAPI) -> InboxDispatcher:
    dispatcher = app_state(app).inbox_dispatcher
    assert isinstance(dispatcher, InboxDispatcher)
    return dispatcher


async def _tree(app: FastAPI) -> tuple[str, list[str]]:
    """A root thread and two finished agents below it, with nothing running."""
    root = await app_state(app).conversations.create_conversation(OPERATOR_ID, title="root")
    threads: list[str] = []
    for handle in ("reader", "parser"):
        started = await launcher_of(app).launch(
            OPERATOR_ID,
            builtin_roster()["explorer"],
            "look into it",
            handle=handle,
            parent=SubagentParent(conversation_id=root),
        )
        threads.append(started.conversation_id)
    await settle(app)
    return root, threads


def _count_submits(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replaces the submit with one that starts no run, so nothing else spends the budget."""
    submitted: list[str] = []

    async def submit(
        _self: UnattendedTurns, *, conversation_id: str, run_id: str, **_kwargs: object
    ) -> ChatCreated:
        submitted.append(conversation_id)
        return ChatCreated(run_id=run_id, conversation_id=conversation_id)

    monkeypatch.setattr(UnattendedTurns, "submit", submit)
    return submitted


def _overlap(monkeypatch: pytest.MonkeyPatch, parties: int) -> None:
    """Holds each wake inside its composition until ``parties`` of them are there, or until
    no other is coming."""
    real = ThreadComposer.resolve
    arrived = 0
    together = asyncio.Event()

    async def resolve(self: ThreadComposer, owner_id: str, conversation_id: str) -> ThreadTurn:
        nonlocal arrived
        arrived += 1
        if arrived == parties:
            together.set()
        try:
            async with asyncio.timeout(0.5):
                _ = await together.wait()
        except TimeoutError:
            pass
        return await real(self, owner_id, conversation_id)

    monkeypatch.setattr(ThreadComposer, "resolve", resolve)


async def _dispatch(app: FastAPI, thread: str) -> None:
    _ = app_state(app).runs.inbox(thread, OPERATOR_ID).enqueue("a report", source="subagent")
    await _dispatcher(app).dispatch(OPERATOR_ID, thread)


async def test_overlapping_wakes_of_one_tree_are_each_counted(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        root, threads = await _tree(app)
        submitted = _count_submits(monkeypatch)
        _overlap(monkeypatch, 2)
        before = _dispatcher(app).unattended_turns(root)

        _ = await asyncio.gather(*(_dispatch(app, thread) for thread in threads))

        assert sorted(submitted) == sorted(threads)
        assert _dispatcher(app).unattended_turns(root) == before + 2


async def test_overlapping_wakes_cannot_share_the_last_turn_of_the_budget(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        root, threads = await _tree(app)
        submitted = _count_submits(monkeypatch)
        dispatcher = _dispatcher(app)
        while dispatcher.unattended_turns(root) < WAKE_CHAIN_LIMIT - 1:
            await _dispatch(app, threads[0])
        submitted.clear()
        _overlap(monkeypatch, 2)

        _ = await asyncio.gather(*(_dispatch(app, thread) for thread in threads))

        assert len(submitted) == 1
        assert dispatcher.unattended_turns(root) == WAKE_CHAIN_LIMIT
        assert [dispatcher.stalled(thread) for thread in threads].count(True) == 1


async def test_an_operator_turn_during_a_wake_still_clears_the_budget(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        root, threads = await _tree(app)
        _ = _count_submits(monkeypatch)
        dispatcher = _dispatcher(app)
        for _ in range(5):
            await _dispatch(app, threads[0])
        real = ThreadComposer.resolve
        run = Run(
            id="operator-turn",
            kind="chat",
            owner_id=OPERATOR_ID,
            stream=RunStream(),
            conversation_id=root,
        )

        async def resolve(self: ThreadComposer, owner_id: str, conversation_id: str) -> ThreadTurn:
            dispatcher.observed(run)
            return await real(self, owner_id, conversation_id)

        monkeypatch.setattr(ThreadComposer, "resolve", resolve)
        await _dispatch(app, threads[0])
        monkeypatch.setattr(ThreadComposer, "resolve", real)

        assert dispatcher.unattended_turns(root) <= 1
        await dispatcher.settled(run, False)


async def test_an_operator_turn_in_an_agent_thread_no_longer_cached_clears_the_budget(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        root, threads = await _tree(app)
        _ = _count_submits(monkeypatch)
        dispatcher = _dispatcher(app)
        for _ in range(3):
            await _dispatch(app, threads[0])
        assert dispatcher.unattended_turns(root) >= 3
        for other in range(600):  # past what the dispatcher remembers
            dispatcher.remember_root(f"other-{other}", "elsewhere")
        run = Run(
            id="operator-turn",
            kind="chat",
            owner_id=OPERATOR_ID,
            stream=RunStream(),
            conversation_id=threads[0],
        )

        dispatcher.observed(run)
        await dispatcher.settled(run, False)

        assert dispatcher.unattended_turns(root) == 0


async def test_a_failed_root_lookup_still_dispatches_what_is_queued(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        _, threads = await _tree(app)
        dispatcher = _dispatcher(app)
        run = Run(
            id="operator-turn",
            kind="chat",
            owner_id=OPERATOR_ID,
            stream=RunStream(),
            conversation_id=threads[0],
        )
        dispatched: list[str] = []

        async def broken(_self: InboxDispatcher, _conversation_id: str) -> str:
            raise RuntimeError("database is locked")

        async def dispatch(_self: InboxDispatcher, _owner_id: str, conversation_id: str) -> None:
            dispatched.append(conversation_id)

        monkeypatch.setattr(InboxDispatcher, "root_of", broken)
        monkeypatch.setattr(InboxDispatcher, "dispatch", dispatch)
        dispatcher.observed(run)
        await dispatcher.settled(run, False)

        assert dispatched == [threads[0]]


async def test_a_wake_that_opens_no_turn_spends_nothing(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        root, threads = await _tree(app)
        dispatcher = _dispatcher(app)
        before = dispatcher.unattended_turns(root)

        async def gone(*_args: object, **_kwargs: object) -> ChatCreated:
            raise HTTPException(status_code=404, detail="endpoint not found")

        with monkeypatch.context() as broken:
            broken.setattr(UnattendedTurns, "submit", gone)
            await _dispatch(app, threads[0])
        assert dispatcher.unattended_turns(root) == before

        with monkeypatch.context() as broken:
            broken.setattr(ThreadComposer, "resolve", gone)
            await _dispatch(app, threads[1])
        assert dispatcher.unattended_turns(root) == before
        assert dispatcher.stalled(threads[1])


async def test_a_deleted_root_is_forgotten_and_a_deleted_thread_stops_waiting(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        root, threads = await _tree(app)
        dispatcher = _dispatcher(app)
        dispatcher.spend_budget(root)
        for thread in threads:
            await _dispatch(app, thread)
        assert all(dispatcher.stalled(thread) for thread in threads)

        dispatcher.forget_threads({threads[0]})
        assert [dispatcher.stalled(thread) for thread in threads] == [False, True]
        assert dispatcher.unattended_turns(root) == WAKE_CHAIN_LIMIT

        dispatcher.forget_threads({root})
        assert not dispatcher.stalled(threads[1])
        assert dispatcher.unattended_turns(root) == 0
