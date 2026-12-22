"""A live stream of a thread ends once the thread is private and the area locks."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from typing import cast

import pytest
from fastapi import Request
from fastapi.responses import StreamingResponse
from starlette.types import Message

import routes.private_stream as private_stream
from routes.browser import view
from routes.deps import OPERATOR_ID
from routes.previews import proxy_http
from routes.runs import stream_run_events
from runs import Run
from runs.events import AnswerDelta
from services.private_area import PrivateArea

from .test_browser_route import FakeLive, FakeManager
from .test_previews_route import fake_previews
from .test_private_lock import Area, locked_app

#: Far longer than a poll, far shorter than the keepalive that would end a wait for a frame.
_SOON_S = 2.0


@pytest.fixture(autouse=True)
def quick_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(private_stream, "LOCK_POLL_S", 0.02)


def _request(env: Area, *, token: bool = False) -> Request:
    state = {"via_api_token": True} if token else {}
    return Request({"type": "http", "app": env.app, "headers": [], "state": state})


def _body(response: StreamingResponse) -> AsyncGenerator[str]:
    return cast("AsyncGenerator[str]", cast(object, response.body_iterator))


async def _ends(frames: AsyncIterator[str]) -> list[str]:
    async def rest() -> list[str]:
        return [frame async for frame in frames]

    return await asyncio.wait_for(rest(), _SOON_S)


async def _parked_run(env: Area, thread: str, done: asyncio.Event) -> Run:
    async def waits(run: Run) -> None:
        _ = run.emit(AnswerDelta(text="hi"))
        _ = await done.wait()

    run = env.state.runs.submit(
        kind="chat", owner_id=OPERATOR_ID, orchestrator=waits, conversation_id=thread
    )
    while run.stream.last_seq == 0:
        await asyncio.sleep(0)
    return run


async def _until_answer(frames: AsyncGenerator[str]) -> None:
    while "answer.delta" not in await asyncio.wait_for(anext(frames), _SOON_S):
        pass


async def test_a_runs_events_end_when_its_thread_moves_and_the_area_locks():
    async with locked_app() as env:
        done = asyncio.Event()
        run = await _parked_run(env, env.plain, done)
        frames = _body(await stream_run_events(run.id, _request(env)))
        await _until_answer(frames)

        await env.unlock()
        _ = await env.state.private_area.set_private(OPERATOR_ID, env.plain, True)
        _ = run.emit(AnswerDelta(text="while open"))
        assert "while open" in await asyncio.wait_for(anext(frames), _SOON_S)

        env.lock()
        _ = run.emit(AnswerDelta(text="secret"))
        assert not any("secret" in frame for frame in await _ends(frames))
        # Nobody watches a run they can't see, or its notices would be held back for them.
        assert run.stream.watcher_count == 0

        again = await env.client.get(f"/runs/{run.id}/events")
        assert (again.status_code, again.json()) == (403, {"detail": "private_locked"})
        done.set()


async def test_a_quiet_run_stream_ends_too():
    async with locked_app() as env:
        done = asyncio.Event()
        await env.unlock()
        run = await _parked_run(env, env.hidden, done)
        frames = _body(await stream_run_events(run.id, _request(env)))
        await _until_answer(frames)
        env.lock()
        assert await _ends(frames) == []
        done.set()


async def test_an_api_token_loses_a_thread_as_soon_as_it_is_private():
    async with locked_app() as env:
        done = asyncio.Event()
        run = await _parked_run(env, env.plain, done)
        frames = _body(await stream_run_events(run.id, _request(env, token=True)))
        await _until_answer(frames)
        await env.unlock()
        _ = await env.state.private_area.set_private(OPERATOR_ID, env.plain, True)
        assert await _ends(frames) == []
        done.set()


async def test_an_ordinary_threads_run_streams_on_while_the_area_is_locked():
    async with locked_app() as env:
        done = asyncio.Event()
        run = await _parked_run(env, env.plain, done)
        frames = _body(await stream_run_events(run.id, _request(env)))
        await _until_answer(frames)
        await asyncio.sleep(0.1)
        _ = run.emit(AnswerDelta(text="more"))
        done.set()
        assert any("more" in frame for frame in await _ends(frames))


async def test_a_preview_asks_once_a_poll_and_is_cut_when_its_thread_moves(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(private_stream, "LOCK_POLL_S", 0.5)
    pieces = 20
    asked: list[str] = []
    is_private = PrivateArea.is_private

    async def counted(self: PrivateArea, conversation_id: str) -> bool:
        asked.append(conversation_id)
        return await is_private(self, conversation_id)

    monkeypatch.setattr(PrivateArea, "is_private", counted)
    more = asyncio.Event()

    async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        _ = await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\n\r\n")
        for _ in range(pieces):
            writer.write(b"x")
            await writer.drain()
            _ = await more.wait()
            more.clear()
        _ = await reader.read()
        writer.close()

    async with locked_app() as env, await asyncio.start_server(upstream, "127.0.0.1") as server:
        port = cast(int, server.sockets[0].getsockname()[1])
        env.state.previews = fake_previews("tok", port, workspace=f"{env.plain}/w1")
        scope = {"method": "GET", "path": "/", "query_string": b""}
        request = Request({**_request(env).scope, **scope}, receive=_no_body)
        response = await proxy_http("tok", "", request)
        assert isinstance(response, StreamingResponse)
        chunks = _body(response)
        for _ in range(pieces):
            assert await asyncio.wait_for(anext(chunks), _SOON_S)
            more.set()
        assert len(asked) <= 2

        await env.unlock()
        _ = await env.state.private_area.set_private(OPERATOR_ID, env.plain, True)
        env.lock()
        assert await _ends(chunks) == []


async def _no_body() -> Message:
    return {"type": "http.request", "body": b"", "more_body": False}


async def _watch_browser(env: Area, thread: str) -> tuple[FakeLive, AsyncGenerator[str]]:
    live = FakeLive()
    env.app.state.browser_sessions = FakeManager(live, key=thread)
    frames = _body(await view(_request(env), thread))
    assert '"type":"frame"' in await asyncio.wait_for(anext(frames), _SOON_S)
    return live, frames


async def test_the_screencast_is_cut_when_the_area_locks():
    async with locked_app() as env:
        await env.unlock()
        live, frames = await _watch_browser(env, env.hidden)
        env.lock()
        # The browser itself is still open, so the stream must not say that it closed.
        assert await _ends(frames) == []
        assert live.session.page.context.cdp.sent[-1][0] == "Page.stopScreencast"
        again = await env.client.get(f"/browser/session/{env.hidden}/view")
        assert again.status_code == 403


async def test_the_screencast_is_cut_when_its_thread_moves_and_the_area_locks():
    async with locked_app() as env:
        _live, frames = await _watch_browser(env, env.plain)
        await env.unlock()
        _ = await env.state.private_area.set_private(OPERATOR_ID, env.plain, True)
        env.lock()
        assert await _ends(frames) == []
