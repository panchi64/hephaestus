"""What stays shut while the Private area is locked, by ids other than the thread's own."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx2
from fastapi import FastAPI, Request
from pydantic import JsonValue
from sqlmodel import Session

from core.db import in_session
from plugins.routines.models import TaskRun
from plugins.routines.services.store import RoutineStore
from routes.deps import OPERATOR_ID, AppState, app_state
from routes.notifications import shown_events
from services.channels import ChannelLinks
from services.notification_channels import ChannelHealth
from services.notification_view import NotificationView

from ._helpers import client_app
from ._json import arr, json_body, json_list, n, obj, s

PIN = "4821"


@dataclass
class Area:
    client: httpx2.AsyncClient
    app: FastAPI
    state: AppState
    #: A private thread and an ordinary one.
    hidden: str
    plain: str

    async def unlock(self) -> None:
        assert await self.state.private_area.unlock(OPERATOR_ID, PIN)

    def lock(self) -> None:
        self.state.private_area.lock()


@asynccontextmanager
async def locked_app(home: Path | None = None) -> AsyncGenerator[Area]:
    """An app with one private and one ordinary thread, the area locked."""
    async with client_app(home=home) as (client, app):
        state = app_state(app)
        await state.private_area.set_pin(OPERATOR_ID, PIN)
        hidden = await state.conversations.create_conversation(OPERATOR_ID, private=True)
        plain = await state.conversations.create_conversation(OPERATOR_ID)
        state.private_area.lock()
        yield Area(client, app, state, hidden, plain)


async def test_a_private_threads_versions_stay_shut():
    async with locked_app() as env:
        history = env.state.workspace_history
        secret = await history.capture(
            OPERATOR_ID, env.hidden, run_id=None, files={"a.txt": b"secret"}
        )
        open_one = await history.capture(
            OPERATOR_ID, env.plain, run_id=None, files={"a.txt": b"open"}
        )
        artifact = await env.state.artifacts.publish(
            OPERATOR_ID, env.hidden, filename="a.txt", content=b"secret"
        )
        base = f"/views/snapshots/{secret.id}"
        reads = [
            f"{base}/files",
            f"{base}/file?path=a.txt",
            f"{base}/diff",
            f"/views/snapshots/{open_one.id}/diff?base={secret.id}",
            f"/views/{artifact.id}/content",
            f"/commands?conversation_id={env.hidden}",
        ]

        for path in reads:
            assert (await env.client.get(path)).status_code == 403, path
        kept = await env.client.post(f"{base}/keeper", json={"keeper": True})
        assert kept.status_code == 403
        assert (await env.client.get(f"/views/snapshots/{open_one.id}/files")).status_code == 200

        await env.unlock()
        for path in reads:
            assert (await env.client.get(path)).status_code == 200, path


def _titles(body: dict[str, JsonValue]) -> list[str]:
    return [s(obj(item)["title"]) for item in arr(body["items"])]


async def test_a_notice_written_before_the_move_is_hidden_while_locked():
    async with locked_app() as env:
        service = env.state.notifications
        await env.unlock()
        moving = await env.state.conversations.create_conversation(OPERATOR_ID)
        before = await service.notify(
            OPERATOR_ID, "system", "Divorce plan", "the text", conversation_id=moving
        )
        _ = await service.notify(OPERATOR_ID, "system", "ordinary", conversation_id=env.plain)
        _ = await env.state.private_area.set_private(OPERATOR_ID, moving, True)
        env.lock()

        listed = json_body(await env.client.get("/notifications"))
        assert (_titles(listed), listed["unreadCount"]) == (["ordinary"], 1)
        read = json_body(await env.client.post("/notifications/read_all"))
        assert read == {"updated": 1}
        deleted = await env.client.post("/notifications/delete", json={"ids": [before.id]})
        assert json_body(deleted) == {"deleted": 0}

        request = Request({"type": "http", "app": env.app, "headers": [], "state": {}})
        events = shown_events(request, 0)
        seen = [(await asyncio.wait_for(anext(events), 1)).notification.title for _ in range(2)]
        await events.aclose()
        assert seen == ["ordinary", "ordinary"]  # created, then read

        await env.unlock()
        listed = json_body(await env.client.get("/notifications"))
        assert (_titles(listed), listed["unreadCount"]) == (["ordinary", "Divorce plan"], 1)


async def test_a_deleted_notice_is_sent_without_what_it_said():
    async with locked_app() as env:
        await env.unlock()
        gone = await env.state.notifications.notify(
            OPERATOR_ID, "system", "Divorce plan", "the text", conversation_id=env.hidden
        )
        _ = await env.client.post("/notifications/delete", json={"ids": [gone.id]})

        request = Request({"type": "http", "app": env.app, "headers": [], "state": {}})
        events = shown_events(request, 0)
        event = await asyncio.wait_for(anext(events), 1)
        await events.aclose()
        note = event.notification
        assert (event.kind, note.id) == ("deleted", gone.id)
        assert (note.title, note.body, note.conversation_id) == ("", None, None)


class SentChannel:
    key: str = "test"
    label: str = "TEST"

    def __init__(self) -> None:
        self.sent: list[NotificationView] = []

    async def health(self, owner_id: str) -> ChannelHealth:
        del owner_id
        return ChannelHealth(self.key, self.label, True, "nominal", "")

    async def deliver(self, view: NotificationView) -> None:
        self.sent.append(view)

    async def close(self) -> None:
        return None


async def test_nothing_of_a_private_thread_leaves_over_a_channel():
    async with locked_app() as env:
        channel = SentChannel()
        service = env.state.notifications
        service.channels = [channel]
        for thread in (env.hidden, env.plain):
            _ = await service.notify(
                OPERATOR_ID, "approval_needed", "Named thing", "words", conversation_id=thread
            )
        await service.flush_deliveries()

        sent = {view.conversation_id: (view.title, view.body) for view in channel.sent}
        assert sent[env.hidden] == ("A private thread needs your attention", None)
        assert sent[env.plain] == ("Named thing", "words")


async def test_private_runs_are_not_counted_while_locked():
    async with locked_app() as env:
        release = asyncio.Event()

        async def waits(_run: object) -> None:
            _ = await release.wait()

        for thread in (env.hidden, env.plain):
            _ = env.state.runs.submit(
                kind="chat", owner_id=OPERATOR_ID, orchestrator=waits, conversation_id=thread
            )

        locked = json_body(await env.client.get("/overview"))
        await env.unlock()
        opened = json_body(await env.client.get("/overview"))
        release.set()

    assert (n(locked["active_run_count"]), n(opened["active_run_count"])) == (1, 2)


async def test_a_routines_private_thread_and_runs_stay_shut():
    async with locked_app() as env:
        created = await env.client.post(
            "/tasks",
            json={
                "kind": "agent",
                "title": "Audit",
                "prompt": "audit",
                "schedule": {"type": "once", "runAt": "2099-01-01T00:00:00Z"},
                "output": "chat",
            },
        )
        task = s(json_body(created)["id"])
        store = env.state.services.get(RoutineStore)
        await store.attach_thread(task, env.hidden)

        def seed(session: Session) -> None:
            for thread, outcome in ((env.hidden, "error"), (env.plain, "ok"), (None, "skipped")):
                session.add(TaskRun(task_id=task, conversation_id=thread, outcome=outcome))

        await in_session(env.state.db_engine, seed)

        def ended(row: JsonValue) -> set[str]:
            return {s(obj(run)["outcome"]) for run in arr(obj(row)["recentRuns"])}

        rows = arr(json_body(await env.client.get("/tasks"))["items"])
        assert obj(rows[0])["conversationId"] is None
        assert ended(rows[0]) == {"ok", "skipped"}
        await env.unlock()
        rows = arr(json_body(await env.client.get("/tasks"))["items"])
        assert obj(rows[0])["conversationId"] == env.hidden
        assert ended(rows[0]) == {"error", "ok", "skipped"}


async def test_a_channel_link_to_a_private_thread_is_not_listed_while_locked():
    async with locked_app() as env:
        links = env.state.services.get(ChannelLinks)
        await links.link(OPERATOR_ID, "discord", "one", env.hidden)
        await links.link(OPERATOR_ID, "discord", "two", env.plain)

        locked = json_list(await env.client.get("/channels/links"))
        await env.unlock()
        opened = json_list(await env.client.get("/channels/links"))

    assert [obj(row)["address"] for row in locked] == ["two"]
    assert len(opened) == 2
