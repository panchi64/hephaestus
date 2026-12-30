"""The WebSocket that carries the app's event streams, driven as the server drives it."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import cast

import pytest
from fastapi import FastAPI
from pydantic import JsonValue
from starlette.types import Message, Scope

from routes import private_stream, stream_socket
from routes.deps import OPERATOR_ID, app_state
from runs import Run
from runs.events import AnswerDelta

from ._helpers import client_app
from ._json import json_body, n, obj, parse_json, s
from .test_private_lock import locked_app

PASSWORD = {"password": "correct horse"}
OUR_PAGE = "http://localhost:5173"
API_HOST = "heph.lan"
NOTIFICATIONS = "/notifications/stream"


@dataclass
class Socket:
    inbox: asyncio.Queue[Message] = field(default_factory=asyncio.Queue)
    outbox: asyncio.Queue[Message] = field(default_factory=asyncio.Queue)

    def leave(self) -> None:
        self.inbox.put_nowait({"type": "websocket.disconnect", "code": 1001})

    def ask(self, path: str, **rest: str | int) -> None:
        text = json.dumps({"path": path, **rest})
        self.inbox.put_nowait({"type": "websocket.receive", "text": text})

    async def next(self) -> Message:
        async with asyncio.timeout(5):
            return await self.outbox.get()

    async def answer(self) -> dict[str, JsonValue]:
        message = await self.next()
        assert message["type"] == "websocket.send", message
        text: object = message.get("text")
        assert isinstance(text, str)
        return obj(parse_json(text))

    async def frame(self) -> str:
        """The next event, past the keepalives."""
        while True:
            message = await self.next()
            assert message["type"] == "websocket.send", message
            data: object = message.get("bytes")
            assert isinstance(data, bytes)
            if not data.startswith(b":"):
                return data.decode()


@asynccontextmanager
async def _socket(
    app: FastAPI, *, origin: str | None = OUR_PAGE, cookie: str | None = None
) -> AsyncGenerator[Socket]:
    socket = Socket()
    socket.inbox.put_nowait({"type": "websocket.connect"})
    headers = [(b"host", API_HOST.encode())]
    if origin:
        headers.append((b"origin", origin.encode()))
    if cookie:
        headers.append((b"cookie", cookie.encode()))
    scope: Scope = {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "ws",
        "path": "/stream",
        "raw_path": b"/stream",
        "root_path": "",
        "query_string": b"",
        "headers": headers,
        "client": ("test", 1),
        "server": ("test", 80),
        "subprotocols": [],
    }
    task = asyncio.create_task(app(scope, socket.inbox.get, socket.outbox.put))
    try:
        yield socket
    finally:
        socket.leave()
        _ = await asyncio.wait_for(task, 5)


async def _accepted(socket: Socket) -> None:
    assert (await socket.next())["type"] == "websocket.accept"


async def _closed(socket: Socket) -> int:
    message = await socket.next()
    assert message["type"] == "websocket.close", message
    return cast(int, message["code"])


async def _until(met: object) -> None:
    assert callable(met)
    async with asyncio.timeout(5):
        while not met():
            await asyncio.sleep(0.01)


async def test_a_stream_arrives_as_it_would_over_http_and_resumes_where_asked():
    async with client_app() as (_client, app):
        service = app_state(app).notifications
        start = service.last_seq
        for title in ("a", "b"):
            _ = await service.notify(OPERATOR_ID, "system", title)
        async with _socket(app) as socket:
            await _accepted(socket)
            socket.ask(NOTIFICATIONS, last_event_id=start + 1)
            assert await socket.answer() == {"status": 200}
            frame = await socket.frame()
            assert frame.startswith(f"id: {start + 2}\ndata: ")
            assert frame.endswith("\n\n")
            assert (await socket.frame()).startswith("event: threads\n")

            _ = await service.notify(OPERATOR_ID, "system", "c")
            data = (await socket.frame()).split("data: ", 1)[1]
            assert n(obj(parse_json(data))["seq"]) == start + 3


async def test_leaving_detaches_from_the_stream():
    async with client_app() as (_client, app):
        service = app_state(app).notifications
        async with _socket(app) as socket:
            await _accepted(socket)
            socket.ask(NOTIFICATIONS)
            _ = await socket.answer()
            await _until(lambda: service.subscriber_count == 1)
            socket.leave()
            await _until(lambda: service.subscriber_count == 0)


async def test_a_run_that_ends_closes_the_socket():
    async def hello(run: Run) -> None:
        _ = run.emit(AnswerDelta(text="hi"))

    async with client_app() as (_client, app):
        run = app_state(app).runs.submit(kind="chat", owner_id=OPERATOR_ID, orchestrator=hello)
        async with _socket(app) as socket:
            await _accepted(socket)
            socket.ask(f"/runs/{run.id}/events")
            assert await socket.answer() == {"status": 200}
            frames: list[str] = []
            while (message := await socket.next())["type"] != "websocket.close":
                data: object = message.get("bytes")
                assert isinstance(data, bytes)
                frames.append(data.decode())
            assert any('"answer.delta"' in frame for frame in frames)
            assert '"run.ended"' in frames[-1]


async def test_the_streams_own_gate_answers_with_its_status():
    async with client_app(auth_enabled=True, passphrase=None) as (client, app):
        setup = await client.post("/setup", json=PASSWORD)
        token = s(json_body(setup)["token"])
        cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
        assert cookie

        async def status(path: str, cookie: str | None = None, **ask: str) -> int:
            async with _socket(app, cookie=cookie) as socket:
                await _accepted(socket)
                socket.ask(path, **ask)
                return int(n((await socket.answer())["status"]))

        assert await status(NOTIFICATIONS, token=token) == 200
        assert await status(NOTIFICATIONS) == 401
        assert await status(NOTIFICATIONS, token="wrong") == 401
        # A browser sends the cookie whichever page opened the socket.
        assert await status(NOTIFICATIONS, cookie=cookie) == 401
        assert await status("/runs/nope/events", token=token) == 404
        # Readable over HTTP with this token, and still not carried.
        assert await status("/conversations", token=token) == 400

        issued = await client.post("/tokens", json={"label": "t", "scopes": ["tasks"]})
        scoped = s(json_body(issued)["token"])
        assert await status(NOTIFICATIONS, token=scoped) == 200
        assert await status("/runs/nope/events", token=scoped) == 403

        app_state(app).vault.lock()
        assert await status(NOTIFICATIONS, token=token) in (401, 423)


async def test_a_private_thread_is_refused_while_locked_and_let_go_when_it_locks(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(private_stream, "LOCK_POLL_S", 0.02)
    done = asyncio.Event()

    async def waits(run: Run) -> None:
        _ = run.emit(AnswerDelta(text="hi"))
        _ = await done.wait()

    async with locked_app() as env:
        run = env.state.runs.submit(
            kind="chat", owner_id=OPERATOR_ID, orchestrator=waits, conversation_id=env.hidden
        )
        async with _socket(env.app) as socket:
            await _accepted(socket)
            socket.ask(f"/runs/{run.id}/events")
            answer = await socket.answer()
            assert answer["status"] == 403
            # The client tells a lock from another refusal by the body.
            over_http = await env.client.get(f"/runs/{run.id}/events")
            assert parse_json(s(answer["body"])) == json_body(over_http)
        await env.unlock()
        async with _socket(env.app) as socket:
            await _accepted(socket)
            socket.ask(f"/runs/{run.id}/events")
            assert await socket.answer() == {"status": 200}
            env.lock()
            while (await socket.next())["type"] != "websocket.close":
                pass
        done.set()


@pytest.mark.parametrize(
    ("origin", "let_in"),
    [
        (OUR_PAGE, True),
        (None, True),
        (f"https://{API_HOST}", True),
        (f"https://{API_HOST}:8443", False),
        ("https://evil.example", False),
        ("null", False),
    ],
)
async def test_only_our_own_page_may_open_one_from_a_browser(origin: str | None, let_in: bool):
    async with client_app() as (_client, app), _socket(app, origin=origin) as socket:
        first = await socket.next()
        assert first["type"] == ("websocket.accept" if let_in else "websocket.close")


async def test_a_first_message_that_never_comes_or_makes_no_sense_closes_it(
    monkeypatch: pytest.MonkeyPatch,
):
    async with client_app() as (_client, app):
        async with _socket(app) as socket:
            await _accepted(socket)
            socket.inbox.put_nowait({"type": "websocket.receive", "text": "hello"})
            assert await _closed(socket) == stream_socket.BAD_REQUEST_CODE
        monkeypatch.setattr(stream_socket, "HELLO_TIMEOUT_S", 0.02)
        async with _socket(app) as socket:
            await _accepted(socket)
            assert await _closed(socket) == stream_socket.BAD_REQUEST_CODE
