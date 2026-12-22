"""What a deleted private thread leaves behind must not read as an ordinary thread's."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import override

import pytest
from pydantic import JsonValue
from sqlmodel import Session, select

from core.db import in_session
from models.notification import Notification
from models.subagent import SubagentRecord
from plugins.routines.models import TaskRun
from plugins.routines.scheduler import SchedulerService
from plugins.routines.services.corpus import routine_runs_adapter
from plugins.routines.services.store import RoutineStore
from routes.deps import OPERATOR_ID, app_state
from runs import Run
from runs.events import AnswerDelta
from services import ranking
from services.corpus.records import record_adapters
from services.notification_view import NotificationView
from services.notifications import NotificationService

from ._helpers import client_app
from ._json import arr, json_body, json_list, obj, s
from .test_private_lock import Area, SentChannel, locked_app

SECRET = "zebrafinch settlement"
#: A thread deleted before its runs and previews went with it.
LONG_GONE = "deleted-by-an-older-version"


async def _routine(env: Area) -> str:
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
    return s(json_body(created)["id"])


async def _run_in(env: Area, task: str, thread: str) -> None:
    """A finished run of the routine, in ``thread``."""
    row = f"row-{thread}"

    def start(session: Session) -> None:
        session.add(TaskRun(id=row, task_id=task))

    await in_session(env.state.conversations.engine, start)
    await env.state.services.get(SchedulerService).finalize_task_run(
        row,
        finished_at=datetime.now(UTC),
        outcome="success",
        run_id=None,
        conversation_id=thread,
        summary=SECRET,
    )
    await env.state.services.get(RoutineStore).attach_thread(task, thread)


async def _delete(env: Area, thread: str) -> None:
    await env.unlock()
    assert (await env.client.delete(f"/conversations/{thread}")).status_code == 204
    env.lock()


async def _summaries(env: Area, task: str) -> list[JsonValue]:
    rows = arr(json_body(await env.client.get(f"/tasks/{task}/runs"))["items"])
    return [obj(row)["summary"] for row in rows]


async def _found(env: Area) -> int:
    store = env.state.conversations
    adapter = routine_runs_adapter(store.engine, store.vault)
    hits = await adapter.retrieve(
        OPERATOR_ID, SECRET, None, None, ranking.tokens(SECRET), limit=5, include_private=False
    )
    return len(hits)


# --- routine runs --------------------------------------------------------------------------


async def test_deleting_a_private_thread_takes_what_its_routine_runs_said():
    async with locked_app() as env:
        task = await _routine(env)
        await _run_in(env, task, env.hidden)
        assert await _summaries(env, task) == []

        await _delete(env, env.hidden)
        assert await _summaries(env, task) == [None]
        assert await _found(env) == 0
        # Gone, not hidden.
        await env.unlock()
        assert await _summaries(env, task) == [None]


async def test_deleting_an_ordinary_thread_keeps_what_its_routine_runs_said():
    async with locked_app() as env:
        task = await _routine(env)
        await _run_in(env, task, env.plain)
        await _delete(env, env.plain)
        assert await _summaries(env, task) == [SECRET]
        assert await _found(env) == 1


async def test_a_run_whose_thread_is_unaccounted_for_shows_without_its_text():
    async with locked_app() as env:
        task = await _routine(env)
        await _run_in(env, task, LONG_GONE)
        assert await _summaries(env, task) == [None]
        assert await _found(env) == 0
        await env.unlock()
        assert await _summaries(env, task) == [SECRET]


async def test_no_run_is_doubted_before_a_pin_is_set():
    async with client_app() as (client, app):
        env = Area(client, app, app_state(app), "", "")
        task = await _routine(env)
        await _run_in(env, task, LONG_GONE)
        assert await _summaries(env, task) == [SECRET]
        assert await _found(env) == 1


# --- runs held in memory -------------------------------------------------------------------


async def test_a_deleted_private_threads_run_stays_shut():
    async with locked_app() as env:

        async def answers(run: Run) -> None:
            _ = run.emit(AnswerDelta(text=SECRET))

        await env.unlock()
        run = env.state.runs.submit(
            kind="chat", owner_id=OPERATOR_ID, orchestrator=answers, conversation_id=env.hidden
        )
        await run.wait()
        await _delete(env, env.hidden)

        for path in (f"/runs/{run.id}/events", f"/runs/{run.id}"):
            assert (await env.client.get(path)).status_code == 403, path
        assert json_list(await env.client.get("/runs?active=false")) == []


# --- notifications ---------------------------------------------------------------------------


class _Held(SentChannel):
    """Holds the delivery queue at its first notification until released."""

    def __init__(self) -> None:
        super().__init__()
        self.reached: asyncio.Event = asyncio.Event()
        self.release: asyncio.Event = asyncio.Event()

    @override
    async def deliver(self, view: NotificationView) -> None:
        self.reached.set()
        _ = await self.release.wait()


async def test_a_queued_delivery_goes_with_its_notification():
    async with locked_app() as env:
        service = env.state.notifications
        held, channel = _Held(), SentChannel()
        service.channels = [held, channel]
        _ = await service.notify(
            OPERATOR_ID, "approval_needed", SECRET, conversation_id=env.hidden, run_id="r1"
        )
        _ = await asyncio.wait_for(held.reached.wait(), 2)
        await _delete(env, env.hidden)
        _ = await service.notify(OPERATOR_ID, "approval_needed", "no thread")
        held.release.set()
        await service.flush_deliveries()
        assert [view.title for view in channel.sent] == ["no thread"]


@pytest.fixture
async def restarted() -> AsyncGenerator[tuple[Area, NotificationService]]:
    """A second notification service over the same rows, as after a restart."""
    async with locked_app() as env:
        store = env.state.conversations
        service = env.state.notifications
        for title, thread in ((SECRET, LONG_GONE), ("no thread", None), ("open", env.plain)):
            _ = await service.notify(OPERATOR_ID, "system", title, conversation_id=thread)
        await service.flush()
        cold = NotificationService(store.engine, store.vault)
        await cold.start()
        assert cold.rehydrate_task is not None
        await cold.rehydrate_task
        yield env, cold
        await cold.stop()


async def test_a_restart_leaves_out_the_notifications_of_a_thread_that_is_gone(
    restarted: tuple[Area, NotificationService],
):
    env, cold = restarted
    items, unread = await cold.list_notifications(OPERATOR_ID)
    assert ({item.title for item in items}, unread) == ({"no thread", "open"}, 2)
    await cold.flush()
    rows = await in_session(
        env.state.conversations.engine, lambda session: session.exec(select(Notification.id)).all()
    )
    assert len(rows) == 3  # what is left over is the operator's to clear


# --- previews and versions ---------------------------------------------------------------


async def test_previews_and_versions_go_with_their_thread():
    async with locked_app() as env:
        artifact = await env.state.artifacts.publish(
            OPERATOR_ID, env.hidden, filename="a.txt", content=b"secret"
        )
        snapshot = await env.state.workspace_history.capture(
            OPERATOR_ID, env.hidden, run_id=None, files={"a.txt": b"secret"}
        )
        await _delete(env, env.hidden)
        await env.unlock()
        for path in (f"/views/{artifact.id}/content", f"/views/snapshots/{snapshot.id}/files"):
            assert (await env.client.get(path)).status_code == 404, path


async def _report(env: Area, parent: str) -> str:
    """A finished sub-agent of ``parent`` with a report. Returns its own thread."""
    store = env.state.conversations
    child = await store.create_conversation(OPERATOR_ID, ephemeral=True)

    def add(session: Session) -> None:
        session.add(
            SubagentRecord(
                owner_id=OPERATOR_ID,
                parent_conversation_id=parent,
                child_conversation_id=child,
                run_id="gone",
                spec_name="explorer",
                handle="finder",
                status="done",
                task_enc=store.vault.encrypt_str("find it"),
                summary_enc=store.vault.encrypt_str(SECRET),
                ended_at=datetime.now(UTC),
            )
        )

    await in_session(store.engine, add)
    return child


async def test_a_sub_agents_versions_go_with_the_thread_that_launched_it():
    async with locked_app() as env:
        child = await _report(env, env.hidden)
        snapshot = await env.state.workspace_history.capture(
            OPERATOR_ID, child, run_id=None, files={"a.txt": b"secret"}
        )
        await _delete(env, env.hidden)
        await env.unlock()
        gone = await env.client.get(f"/views/snapshots/{snapshot.id}/files")
        assert gone.status_code == 404


@pytest.mark.parametrize(("launched_by", "found"), [(LONG_GONE, 0), ("plain", 1)])
async def test_a_report_whose_launching_thread_is_gone_is_not_found(launched_by: str, found: int):
    async with locked_app() as env:
        _ = await _report(env, env.plain if launched_by == "plain" else launched_by)
        store = env.state.conversations
        adapters = {a.source_kind: a for a in record_adapters(store.engine, store.vault)}
        reports = adapters["reports"]
        hits = await reports.retrieve(
            OPERATOR_ID, SECRET, None, None, ranking.tokens(SECRET), limit=5
        )
        assert len(hits) == found


async def test_a_preview_whose_thread_is_unaccounted_for_is_shut_while_locked():
    async with locked_app() as env:
        artifact = await env.state.artifacts.publish(
            OPERATOR_ID, LONG_GONE, filename="a.txt", content=b"secret"
        )
        path = f"/views/{artifact.id}/content"
        assert (await env.client.get(path)).status_code == 403
        await env.unlock()
        assert (await env.client.get(path)).status_code == 200


# --- the store ---------------------------------------------------------------------------


@pytest.mark.parametrize("private", [True, False])
async def test_a_deleted_thread_is_still_known_to_have_been_private(private: bool):
    async with locked_app() as env:
        store = env.state.conversations
        thread = env.hidden if private else env.plain
        await _delete(env, thread)
        assert await store.is_private(thread) is private
        assert (thread in await store.private_among([thread])) is private
        assert (thread in await store.private_ids(OPERATOR_ID)) is private
