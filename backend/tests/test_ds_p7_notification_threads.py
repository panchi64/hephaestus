"""``threads`` events on the notification stream, read through the app's own gate."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import JsonValue
from starlette.types import Message, Scope

from routes.deps import OPERATOR_ID, app_state
from services.thread_list_signal import COALESCE_S

from ._helpers import client_app
from ._json import json_body, n, obj, parse_json, s

PASSWORD = {"password": "correct horse"}
PIN = {"pin": "4821"}
STREAM = "/notifications/stream"


@dataclass(frozen=True)
class Frame:
    fields: tuple[str, ...]
    event: str | None
    id: str | None
    data: dict[str, JsonValue]


def _frame(text: str) -> Frame:
    pairs = [line.split(": ", 1) for line in text.strip().splitlines()]
    values = {name: value for name, value in pairs}
    return Frame(
        tuple(name for name, _ in pairs),
        values.get("event"),
        values.get("id"),
        obj(parse_json(values["data"])),
    )


@dataclass
class Feed:
    frames: list[Frame] = field(default_factory=list)
    ended: asyncio.Event = field(default_factory=asyncio.Event)

    def threads(self) -> list[Frame]:
        return [frame for frame in self.frames if frame.event == "threads"]

    async def quiet(self) -> None:
        await asyncio.sleep(COALESCE_S * 1.6)
        self.frames.clear()

    async def until(self, count: int) -> list[Frame]:
        async with asyncio.timeout(5):
            while len(self.frames) < count:
                await asyncio.sleep(0.005)
        return self.frames


@asynccontextmanager
async def _open(app: FastAPI, headers: dict[str, str]) -> AsyncGenerator[Feed]:
    """The stream as the server would drive it, auth included; the test client's transport
    waits for a body to end."""
    feed = Feed()
    gone = asyncio.Event()
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": STREAM,
        "raw_path": STREAM.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("test", 1),
        "server": ("test", 80),
    }

    async def receive() -> Message:
        _ = await gone.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            assert message["status"] == 200
            return
        body: object = message.get("body")
        assert isinstance(body, bytes)
        if body and not body.startswith(b":"):
            feed.frames.append(_frame(body.decode()))
        if not message.get("more_body"):
            feed.ended.set()

    task = asyncio.create_task(app(scope, receive, send))
    try:
        yield feed
    finally:
        gone.set()
        _ = task.cancel()
        _ = await asyncio.gather(task, return_exceptions=True)


@dataclass
class Env:
    client: httpx2.AsyncClient
    app: FastAPI
    #: The operator's session.
    session: dict[str, str]
    hidden: str
    plain: str

    async def token(self, *scopes: str) -> dict[str, str]:
        issued = await self.client.post("/tokens", json={"label": "t", "scopes": list(scopes)})
        assert issued.status_code == 201
        return {"Authorization": f"Bearer {s(json_body(issued)['token'])}"}

    async def post(self, path: str, body: dict[str, str] | None = None) -> None:
        assert (await self.client.post(path, json=body)).status_code == 200

    async def rename(self, thread: str) -> None:
        await app_state(self.app).conversations.set_title(thread, "renamed")


@pytest.fixture
async def env() -> AsyncGenerator[Env]:
    """Signed in, with the Private area open."""
    async with client_app(auth_enabled=True, passphrase=None) as (client, app):
        assert (await client.post("/setup", json=PASSWORD)).status_code == 200
        assert (await client.post("/private/pin", json=PIN)).status_code == 200
        store = app_state(app).conversations
        cookie = "; ".join(f"{name}={value}" for name, value in client.cookies.items())
        yield Env(
            client,
            app,
            {"Cookie": cookie},
            hidden=await store.create_conversation(OPERATOR_ID, title="t", private=True),
            plain=await store.create_conversation(OPERATOR_ID, title="t"),
        )


async def test_a_threads_event_comes_on_connect_and_with_each_change(env: Env):
    async with _open(env.app, env.session) as feed:
        [first] = await feed.until(1)
        assert first.fields == ("event", "data")
        assert (first.event, set(first.data)) == ("threads", {"version"})
        await feed.quiet()

        await env.rename(env.plain)
        [tick] = await feed.until(1)
        assert tick.event == "threads" and n(tick.data["version"]) > n(first.data["version"])


async def test_the_replay_comes_first_and_keeps_its_ids(env: Env):
    service = app_state(env.app).notifications
    start = service.last_seq
    for title in ("a", "b", "c"):
        _ = await service.notify(OPERATOR_ID, "system", title)

    async with _open(env.app, env.session | {"Last-Event-ID": str(start + 1)}) as feed:
        frames = await feed.until(3)
        assert [(f.event, f.id) for f in frames] == [
            (None, str(start + 2)),
            (None, str(start + 3)),
            ("threads", None),
        ]
        assert [s(obj(f.data["notification"])["title"]) for f in frames[:2]] == ["b", "c"]
        assert frames[0].fields == ("id", "data")
        await feed.quiet()

        _ = await service.notify(OPERATOR_ID, "system", "d")
        [live] = await feed.until(1)
        assert (live.event, live.id) == (None, str(start + 4))


async def test_a_client_of_an_earlier_process_is_sent_what_is_new(env: Env):
    service = app_state(env.app).notifications
    # An earlier process started a second ago and sent fifty events.
    seen = service.last_seq - 1_000 + 50
    _ = await service.notify(OPERATOR_ID, "system", "after the restart")
    async with _open(env.app, env.session | {"Last-Event-ID": str(seen)}) as feed:
        [frame, _threads] = await feed.until(2)
        assert s(obj(frame.data["notification"])["title"]) == "after the restart"


@pytest.mark.parametrize("ahead", [0, 97])
async def test_a_caller_with_nothing_to_replay_is_not_kept_waiting(env: Env, ahead: int):
    service = app_state(env.app).notifications
    for title in ("a", "b"):
        _ = await service.notify(OPERATOR_ID, "system", title)
    headers = env.session | {"Last-Event-ID": str(service.last_seq + ahead)}
    async with _open(env.app, headers) as feed:
        [first] = await feed.until(1)
        assert first.event == "threads"


async def test_private_activity_is_silent_to_a_locked_out_session(env: Env):
    await env.post("/private/lock")
    async with _open(env.app, env.session) as feed:
        await feed.quiet()
        await env.rename(env.hidden)
        await asyncio.sleep(COALESCE_S * 1.6)
        assert feed.frames == []
        await env.rename(env.plain)
        _ = await feed.until(1)


async def test_a_token_gets_threads_events_only_with_the_scope_of_the_list(env: Env):
    notifications_only = await env.token("tasks")
    both = await env.token("tasks", "chat")
    for token, status in ((notifications_only, 403), (both, 200)):
        assert (await env.client.get("/conversations", headers=token)).status_code == status
    async with (
        _open(env.app, notifications_only) as without,
        _open(env.app, both) as with_scope,
    ):
        _ = await with_scope.until(1)
        await with_scope.quiet()
        await env.rename(env.plain)
        _ = await with_scope.until(1)
        _ = await app_state(env.app).notifications.notify(OPERATOR_ID, "system", "a")
        [notification] = await without.until(1)
        assert notification.event is None
        assert without.threads() == []


async def test_the_area_closing_and_opening_is_told_to_a_session_and_never_to_a_token(env: Env):
    token = await env.token("tasks", "chat")
    async with _open(env.app, env.session) as session, _open(env.app, token) as other:
        for act, body in (("/private/lock", None), ("/private/unlock", PIN)):
            await session.quiet()
            await other.quiet()
            await env.post(act, body)
            assert len(await session.until(1)) == 1
            await asyncio.sleep(COALESCE_S * 1.6)
            assert len(session.frames) == 1
            assert other.frames == []


async def test_a_window_that_runs_out_is_told_at_the_next_sweep(
    env: Env, monkeypatch: pytest.MonkeyPatch
):
    area = app_state(env.app).private_area
    async with _open(env.app, env.session) as feed:
        await feed.quiet()
        monkeypatch.setattr(area, "is_unlocked", lambda: False)
        await area.sweep()
        assert len(await feed.until(1)) == 1
        await area.sweep()
        await asyncio.sleep(0.05)
        assert len(feed.frames) == 1


async def test_locking_the_vault_ends_the_stream(env: Env):
    async with _open(env.app, env.session) as feed:
        _ = await feed.until(1)
        await env.post("/auth/lock")
        async with asyncio.timeout(5):
            _ = await feed.ended.wait()


@pytest.mark.parametrize("source", ["notifications", "thread_list"])
async def test_either_feed_dropping_the_client_ends_the_stream(env: Env, source: str):
    async with _open(env.app, env.session) as feed:
        _ = await feed.until(1)
        if source == "thread_list":
            app_state(env.app).thread_list.disconnect()
        else:
            app_state(env.app).vault.lock()
        async with asyncio.timeout(5):
            _ = await feed.ended.wait()
    assert app_state(env.app).notifications.subscriber_count == 0
    assert app_state(env.app).thread_list.subscriber_count == 0
