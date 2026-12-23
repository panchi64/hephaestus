"""What makes the notification stream send a ``threads`` event, who hears it, and its end."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

import httpx2
import pytest
from fastapi import FastAPI, Request
from pydantic_ai.messages import ModelRequest, UserPromptPart

from routes.deps import OPERATOR_ID, app_state
from routes.notifications import stream_notifications
from runs import Run
from services.thread_list_signal import COALESCE_S

from ._helpers import client_app
from ._json import n, obj, parse_json
from .test_subagents_launch import records_of

PASSWORD = {"password": "correct horse"}
PIN = {"pin": "4821"}
THREADS = "event: threads\ndata: "


@dataclass
class Listener:
    versions: list[int] = field(default_factory=list)
    ended: asyncio.Event = field(default_factory=asyncio.Event)

    async def quiet(self) -> None:
        """Let what is owed arrive and forget it, so the next tick is the next change's."""
        await asyncio.sleep(COALESCE_S * 1.6)
        self.versions.clear()

    async def heard(self) -> int:
        async with asyncio.timeout(5):
            while not self.versions:
                await asyncio.sleep(0.005)
        return self.versions[-1]


@asynccontextmanager
async def _following(app: FastAPI) -> AsyncGenerator[Listener]:
    """The route's own response, read chunk by chunk: the test transport buffers a body whole,
    and this one has no end."""
    request = Request({"type": "http", "app": app, "headers": [], "query_string": b""})
    body = (await stream_notifications(request)).body_iterator
    listener = Listener()

    async def read() -> None:
        async for chunk in body:
            assert isinstance(chunk, str)
            if chunk.startswith(THREADS):
                event = obj(parse_json(chunk.removeprefix(THREADS)))
                listener.versions.append(int(n(event["version"])))
        listener.ended.set()

    task = asyncio.create_task(read())
    try:
        yield listener
    finally:
        _ = task.cancel()
        _ = await asyncio.gather(task, return_exceptions=True)


def _prompt(text: str = "hello") -> ModelRequest:
    return ModelRequest(parts=[UserPromptPart(text)])


async def _launch(app: FastAPI, parent: str) -> str:
    subagent_id = f"s-{uuid4().hex}"
    await records_of(app).record(
        subagent_id=subagent_id,
        owner_id=OPERATOR_ID,
        parent_conversation_id=parent,
        root_conversation_id=parent,
        depth=1,
        child_conversation_id=f"c-{uuid4().hex}",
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


async def test_the_version_comes_first_and_each_change_after_it():
    async with client_app() as (client, app):
        store = app_state(app).conversations
        thread = await store.create_conversation(OPERATOR_ID, title="t")
        async with _following(app) as listener:
            first = await listener.heard()
            await listener.quiet()

            async def rename() -> None:
                path = f"/conversations/{thread}"
                assert (await client.patch(path, json={"title": "u"})).status_code == 200

            async def message() -> None:
                _ = store.record_prompt(thread, _prompt())

            async def summary() -> None:
                await store.set_work_summary(thread, "did things")

            async def agent() -> None:
                await store.set_agent_name(thread, "worker")

            async def launch() -> None:
                _ = await _launch(app, thread)

            async def create() -> None:
                _ = await store.create_conversation(OPERATOR_ID, title="new")

            async def scope() -> None:
                await app_state(app).projects.activate(OPERATOR_ID, None)

            async def delete() -> None:
                assert (await client.delete(f"/conversations/{thread}")).status_code == 204

            last = first
            for change in (rename, message, summary, agent, launch, create, scope, delete):
                await change()
                version = await listener.heard()
                assert version > last, change.__name__
                last = version
                await listener.quiet()


async def test_a_stored_message_is_announced_once_its_row_is_written():
    async with client_app() as (_client, app):
        store = app_state(app).conversations
        thread = await store.create_conversation(OPERATOR_ID, title="t")
        told: list[bool] = []
        store.on_listed(lambda _change: told.append(store.pending_writes(thread) > 0))
        _ = store.record_prompt(thread, _prompt())
        await store.written()
        assert len(told) == 2


async def test_a_run_ticks_as_it_starts_parks_and_ends():
    async with client_app() as (_client, app):
        state = app_state(app)
        thread = await state.conversations.create_conversation(OPERATOR_ID, title="t")
        go, park = asyncio.Event(), asyncio.Event()

        async def work(run: Run) -> None:
            _ = await park.wait()
            run.park()

        async def finish(_run: Run) -> None:
            _ = await go.wait()

        async with _following(app) as listener:
            await listener.quiet()
            run = state.runs.submit(
                kind="probe", owner_id=OPERATOR_ID, orchestrator=work, conversation_id=thread
            )
            _ = await listener.heard()
            await listener.quiet()

            park.set()
            _ = await listener.heard()
            assert run.is_parked
            await listener.quiet()

            _ = await state.runs.resume(run.id, finish)
            _ = await listener.heard()
            await listener.quiet()

            go.set()
            _ = await listener.heard()
            assert run.is_terminal


async def test_a_sub_agent_settling_ticks():
    async with client_app() as (_client, app):
        thread = await app_state(app).conversations.create_conversation(OPERATOR_ID, title="t")
        subagent = await _launch(app, thread)
        async with _following(app) as listener:
            await listener.quiet()
            await records_of(app).settle(subagent, status="done", summary="ok")
            _ = await listener.heard()


@asynccontextmanager
async def _with_area() -> AsyncGenerator[tuple[httpx2.AsyncClient, FastAPI]]:
    async with client_app(auth_enabled=True, passphrase=None) as (client, app):
        assert (await client.post("/setup", json=PASSWORD)).status_code == 200
        assert (await client.post("/private/pin", json=PIN)).status_code == 200
        yield client, app


async def test_the_area_locking_and_opening_decides_what_an_open_stream_hears():
    async with _with_area() as (client, app):
        store = app_state(app).conversations
        hidden = await store.create_conversation(OPERATOR_ID, title="t", private=True)
        plain = await store.create_conversation(OPERATOR_ID, title="t")
        async with _following(app) as listener:
            await listener.quiet()
            await store.set_title(hidden, "a")
            _ = await listener.heard()

            assert (await client.post("/private/lock")).status_code == 200
            await listener.quiet()
            await store.set_title(hidden, "b")
            _ = store.record_prompt(hidden, _prompt())
            await store.written()
            await asyncio.sleep(COALESCE_S * 1.6)
            assert listener.versions == []

            await store.set_title(plain, "c")
            _ = await listener.heard()
            await listener.quiet()

            assert (await client.post("/private/unlock", json=PIN)).status_code == 200
            _ = await listener.heard()
            await listener.quiet()
            await store.set_title(hidden, "d")
            _ = await listener.heard()


async def test_a_visible_change_right_after_a_private_one_reaches_a_locked_caller_at_once():
    async with _with_area() as (client, app):
        store = app_state(app).conversations
        signal = app_state(app).thread_list
        hidden = await store.create_conversation(OPERATOR_ID, title="t", private=True)
        plain = await store.create_conversation(OPERATOR_ID, title="t")
        assert (await client.post("/private/lock")).status_code == 200
        async with _following(app) as listener:
            await listener.quiet()
            signal.touch((hidden,))
            await asyncio.sleep(0.01)
            assert listener.versions == []
            loop = asyncio.get_running_loop()
            touched = loop.time()
            signal.touch((plain,))
            _ = await listener.heard()
            assert loop.time() - touched < COALESCE_S / 2


type Act = Callable[[FastAPI, str], Awaitable[None]]


async def _delete(app: FastAPI, thread: str) -> None:
    _ = await app_state(app).conversation_teardown.delete(OPERATOR_ID, thread, discard_branch=True)


async def _spawn_child(app: FastAPI, thread: str) -> None:
    child = await app_state(app).conversations.create_conversation(
        OPERATOR_ID, parent_id=thread, ephemeral=True
    )
    _ = app_state(app).conversations.record_prompt(child, _prompt())


async def _run(app: FastAPI, thread: str) -> None:
    async def nothing(_run: Run) -> None:
        return

    run = app_state(app).runs.submit(
        kind="probe", owner_id=OPERATOR_ID, orchestrator=nothing, conversation_id=thread
    )
    await run.wait()


async def _spawn_agent(app: FastAPI, thread: str) -> None:
    _ = await _launch(app, thread)


@pytest.mark.parametrize("act", [_delete, _spawn_child, _run, _spawn_agent])
async def test_nothing_done_to_a_private_thread_reaches_a_locked_caller(act: Act):
    async with _with_area() as (client, app):
        hidden = await app_state(app).conversations.create_conversation(
            OPERATOR_ID, title="t", private=True
        )
        assert (await client.post("/private/lock")).status_code == 200
        async with _following(app) as listener:
            await listener.quiet()
            await act(app, hidden)
            await asyncio.sleep(COALESCE_S * 1.6)
            assert listener.versions == []


@pytest.mark.parametrize("private", [True, False])
async def test_a_thread_moving_in_or_out_of_the_area_reaches_the_ordinary_audience(private: bool):
    async with _with_area() as (_client, app):
        state = app_state(app)
        thread = await state.conversations.create_conversation(
            OPERATOR_ID, title="t", private=not private
        )
        await asyncio.sleep(COALESCE_S * 1.6)
        before = await anext(state.thread_list.subscribe(lambda: False))
        _ = await state.conversations.set_private(thread, private)
        assert await anext(state.thread_list.subscribe(lambda: False)) > before


async def test_a_thread_stored_before_a_restart_still_reaches_a_locked_caller(tmp_path: Path):
    async with client_app(home=tmp_path) as (_, app):
        thread = await app_state(app).conversations.create_conversation(OPERATOR_ID, title="t")
    async with client_app(home=tmp_path) as (_, app), _following(app) as listener:
        await listener.quiet()
        await app_state(app).conversations.set_title(thread, "u")
        _ = await listener.heard()


async def test_zeroing_only_the_key_ends_the_stream():
    async with client_app() as (_client, app), _following(app) as listener:
        _ = await listener.heard()
        app_state(app).vault.lock()
        async with asyncio.timeout(5):
            _ = await listener.ended.wait()


async def test_shutting_down_ends_the_stream():
    async with client_app() as (_client, app):
        following = _following(app)
        listener = await following.__aenter__()
        _ = await listener.heard()
    async with asyncio.timeout(5):
        _ = await listener.ended.wait()
    _ = await following.__aexit__(None, None, None)
