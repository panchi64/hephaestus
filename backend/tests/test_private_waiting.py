"""The one row that says a private thread waits on the operator while the area is locked."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

from fastapi import Request
from pydantic import JsonValue

from routes.deps import OPERATOR_ID
from routes.notifications import frame, shown_events
from services.notification_view import NotificationView
from services.notifications import NotificationEvent

from ._json import arr, json_body, obj, parse_json, s
from .test_private_lock import Area, locked_app


async def _ask(env: Area, thread: str, run_id: str) -> NotificationView:
    return await env.state.notifications.notify(
        OPERATOR_ID,
        "approval_needed",
        '"Divorce plan" needs approval for send_email',
        "to the lawyer",
        conversation_id=thread,
        run_id=run_id,
    )


async def _listed(env: Area) -> tuple[list[dict[str, JsonValue]], JsonValue]:
    body = json_body(await env.client.get("/notifications"))
    return [obj(item) for item in arr(body["items"])], body["unreadCount"]


def _stream(env: Area, after: int) -> AsyncGenerator[NotificationEvent]:
    request = Request({"type": "http", "app": env.app, "headers": [], "state": {}})
    return shown_events(request, after)


async def _next(events: AsyncGenerator[NotificationEvent]) -> tuple[str, dict[str, JsonValue]]:
    text = frame(await asyncio.wait_for(anext(events), 1))
    data = obj(parse_json(text.split("data: ", 1)[1]))
    return s(data["type"]), obj(data["notification"])


async def test_threads_that_wait_show_as_one_row_that_names_nothing():
    async with locked_app() as env:
        second = await env.state.conversations.create_conversation(OPERATOR_ID, private=True)
        first = await _ask(env, env.hidden, "run-1")
        _ = await _ask(env, second, "run-2")
        _ = await env.state.notifications.notify(
            OPERATOR_ID, "run_completed", "done", conversation_id=env.hidden, run_id="run-0"
        )

        rows, unread = await _listed(env)
        assert unread == 1
        [row] = rows
        assert row == {
            "id": "private-waiting",
            "kind": "private_waiting",
            "title": "A private thread needs your attention",
            "body": None,
            "conversationId": None,
            "runId": None,
            "createdAt": row["createdAt"],
            "readAt": None,
            "resolvedAt": None,
            "private": False,
        }

        await env.unlock()
        rows, unread = await _listed(env)
        assert unread == 3
        assert first.id in [item["id"] for item in rows]
        assert "private-waiting" not in [item["id"] for item in rows]
        assert all(item["private"] for item in rows)


async def test_the_row_goes_once_nothing_waits():
    async with locked_app() as env:
        _ = await _ask(env, env.hidden, "run-1")
        _ = await env.state.notifications.resolve_for_run(OPERATOR_ID, "run-1")
        assert await _listed(env) == ([], 0)


async def test_the_badge_follows_the_row_being_read():
    async with locked_app() as env:
        second = await env.state.conversations.create_conversation(OPERATOR_ID, private=True)
        _ = await _ask(env, env.hidden, "run-1")
        _ = await _ask(env, second, "run-2")

        for path, body in (
            ("/notifications/read", {"ids": ["private-waiting"]}),
            ("/notifications/read_all", None),
        ):
            read = await env.client.post(path, json=body)
            # One row, however many threads stand behind it.
            assert json_body(read) == {"updated": 1}
            rows, unread = await _listed(env)
            assert (len(rows), rows[0]["readAt"] is not None, unread) == (1, True, 0)
            _ = await env.client.post("/notifications/unread", json={"ids": ["private-waiting"]})
            assert (await _listed(env))[1] == 1


async def test_the_row_cannot_be_deleted_from_outside_the_area():
    async with locked_app() as env:
        ask = await _ask(env, env.hidden, "run-1")
        for ids in (["private-waiting"], [ask.id]):
            gone = await env.client.post("/notifications/delete", json={"ids": ids})
            assert json_body(gone) == {"deleted": 0}
        _ = await env.client.post("/notifications/read_all")
        assert json_body(await env.client.post("/notifications/clear_read")) == {"deleted": 0}
        assert len((await _listed(env))[0]) == 1


async def test_the_stream_says_that_something_waits_and_nothing_more():
    async with locked_app() as env:
        second = await env.state.conversations.create_conversation(OPERATOR_ID, private=True)
        service = env.state.notifications
        events = _stream(env, 0)
        _ = await _ask(env, env.hidden, "run-1")
        kind, row = await _next(events)
        assert (kind, row["id"], row["title"], row["conversationId"], row["runId"]) == (
            "notification.created",
            "private-waiting",
            "A private thread needs your attention",
            None,
            None,
        )

        # A second thread starting to wait changes nothing the client may know.
        _ = await _ask(env, second, "run-2")
        _ = await service.notify(OPERATOR_ID, "system", "ordinary")
        assert (await _next(events))[1]["title"] == "ordinary"

        kinds: list[str] = []
        for run_id in ("run-1", "run-2"):
            _ = await service.resolve_for_run(OPERATOR_ID, run_id)
            kinds.append((await _next(events))[0])
        await events.aclose()
        # The first resolution only moves the row's date to the thread still waiting.
        assert kinds == ["notification.created", "notification.deleted"]


async def test_a_replay_holds_nothing_of_a_deleted_private_thread():
    async with locked_app() as env:
        await env.unlock()
        _ = await _ask(env, env.hidden, "run-1")
        await env.state.conversations.delete_conversation(env.hidden)
        _ = await env.state.notifications.delete_for_conversations(OPERATOR_ID, {env.hidden})
        env.lock()
        _ = await env.state.notifications.notify(OPERATOR_ID, "system", "ordinary")

        events = _stream(env, 0)
        frames = [await _next(events)]
        while frames[-1][1]["title"] != "ordinary":
            frames.append(await _next(events))
        await events.aclose()
        assert "Divorce" not in str(frames) and env.hidden not in str(frames)


async def test_moving_a_thread_tells_the_client_which_rows_are_private():
    async with locked_app() as env:
        await env.unlock()
        _ = await _ask(env, env.plain, "run-1")
        after = env.state.notifications.last_seq
        events = _stream(env, after)
        for private in (True, False):
            _ = await env.state.private_area.set_private(OPERATOR_ID, env.plain, private)
            kind, row = await _next(events)
            assert (kind, row["private"]) == ("notification.updated", private)
        await events.aclose()
