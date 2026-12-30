"""Pausing unattended work for a waiting message, through the app."""

from __future__ import annotations

import asyncio

import pytest

from routes.deps import app_state
from runs import Endpoint, Orchestrator, Run, RunStatus

from ._helpers import client_app, patch_model_resolution, settle

ONE = Endpoint(id="ep", name="local", slots=1)


async def _settle() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


def _holding(release: asyncio.Event) -> Orchestrator:
    async def orchestrator(_run: Run) -> None:
        _ = await release.wait()

    return orchestrator


async def test_a_waiting_turn_can_have_unattended_work_step_aside():
    async with client_app() as (client, app):
        runs = app_state(app).runs
        release = asyncio.Event()
        child = runs.submit(
            kind="linked", owner_id="operator", orchestrator=_holding(release), endpoint=ONE
        )
        await _settle()
        assert (await client.post(f"/runs/{child.id}/make-room")).status_code == 409
        chat = runs.submit(
            kind="chat", owner_id="operator", orchestrator=_holding(release), endpoint=ONE
        )
        await _settle()
        queued = [e.body for e in chat.stream.replay() if e.body.type == "run.queued"]
        assert [(q.position, q.can_pause) for q in queued] == [(1, True)]

        paused = await client.post(f"/runs/{chat.id}/make-room")
        assert paused.status_code == 202
        await _settle()
        assert chat.status is RunStatus.running
        assert (await client.post("/runs/unknown/make-room")).status_code == 404
        release.set()
        await child.wait()
        await chat.wait()


async def test_writing_into_a_waiting_thread_moves_its_run_ahead(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with client_app() as (client, app):
        runs = app_state(app).runs
        thread = await app_state(app).conversations.create_conversation("operator", title="t")
        holding, others = asyncio.Event(), asyncio.Event()
        holder = runs.submit(
            kind="chat", owner_id="operator", orchestrator=_holding(holding), endpoint=ONE
        )
        await _settle()
        ahead = runs.submit(
            kind="linked", owner_id="operator", orchestrator=_holding(others), endpoint=ONE
        )
        wake = runs.submit(
            kind="wake",
            owner_id="operator",
            orchestrator=_holding(others),
            conversation_id=thread,
            endpoint=ONE,
        )
        await _settle()
        sent = await client.post("/chat", json={"prompt": "hello", "conversation_id": thread})
        assert sent.status_code == 202
        holding.set()
        await holder.wait()
        await _settle()
        assert wake.status is RunStatus.running
        assert ahead.status is RunStatus.queued
        others.set()
        await wake.wait()
        await ahead.wait()
        await settle(app)
