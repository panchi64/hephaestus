"""A save that fails in the conversation store's final flush still leaves its notice on disk."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from pydantic_ai.messages import ModelRequest, UserPromptPart

from harness import LifecycleRegistry
from models.notification import NotificationKind
from routes.deps import OPERATOR_ID, app_state
from services.conversations import ConversationStore
from services.notifications import NotificationService

from ._helpers import client_app


async def test_a_save_that_fails_in_the_final_flush_is_announced_after_the_restart(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    final_flush = asyncio.Event()
    stop_store = ConversationStore.stop

    async def stop(self: ConversationStore) -> None:
        final_flush.set()
        await stop_store(self)

    async def refuse(*_args: object, **_kwargs: object) -> None:
        _ = await final_flush.wait()
        raise OSError("disk full")

    def no_wait(_base_s: float, _attempt: int) -> float:
        return 0.0

    with monkeypatch.context() as patch:
        patch.setattr(ConversationStore, "stop", stop)
        async with client_app(home=tmp_path) as (_, app):
            store = app_state(app).conversations
            thread = await store.create_conversation(OPERATOR_ID, title="t")
            await store.written()
            patch.setattr("services.conversations.drainer.in_session", refuse)
            patch.setattr("core.worker.backoff_delay", no_wait)
            _ = store.record_prompt(thread, ModelRequest(parts=[UserPromptPart("hi")]))

    async with client_app(home=tmp_path) as (_, app):
        notifications = app_state(app).notifications
        await notifications.rehydrate()
        listed, unread = await notifications.list_notifications(OPERATOR_ID)

    assert [(n.kind, n.conversation_id) for n in listed] == [(NotificationKind.SAVE_FAILED, thread)]
    assert unread == 1


async def test_alerts_stop_before_the_store_and_the_record_after_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    order: list[str] = []
    stop_store = ConversationStore.stop
    stop_deliveries = NotificationService.stop_deliveries
    stop_record = NotificationService.stop

    async def store(self: ConversationStore) -> None:
        order.append("store")
        await stop_store(self)

    async def deliveries(self: NotificationService) -> None:
        order.append("deliveries")
        await stop_deliveries(self)

    async def record(self: NotificationService) -> None:
        order.append("record")
        await stop_record(self)

    monkeypatch.setattr(ConversationStore, "stop", store)
    monkeypatch.setattr(NotificationService, "stop_deliveries", deliveries)
    monkeypatch.setattr(NotificationService, "stop", record)
    async with client_app(home=tmp_path):
        pass

    assert order[:3] == ["deliveries", "store", "record"]


async def test_a_unit_that_outlives_another_stops_right_after_it() -> None:
    stopped: list[str] = []
    registry = LifecycleRegistry()
    for name in ("first", "store", "last"):
        registry.on_stop(name, lambda name=name: stopped.append(name))
    registry.on_stop("record", lambda: stopped.append("record"), outlives="store")
    registry.on_stop("notices", lambda: stopped.append("notices"), outlives="store")
    await registry.stop_all()
    assert stopped == ["last", "store", "notices", "record", "first"]


def test_outliving_an_unregistered_unit_is_refused() -> None:
    with pytest.raises(ValueError, match="store"):
        LifecycleRegistry().on_stop("record", lambda: None, outlives="store")
