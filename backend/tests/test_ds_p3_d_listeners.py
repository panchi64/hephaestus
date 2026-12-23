"""One listener that fails keeps none of the others from hearing of a change."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pydantic_ai import ModelMessage, ModelRequest, UserPromptPart

from core.db import init_db, make_engine
from core.vault import Vault
from services import private_area
from services.library import LibraryWriter
from services.notifications import NotificationService
from services.private_area import PrivateArea
from services.settings_store import SettingsStore

from .test_platform_search import OWNER, Platform, make_platform

PIN = "4821"


@pytest.fixture
async def platform() -> AsyncIterator[Platform]:
    platform = await make_platform()
    yield platform
    await platform.store.stop()


async def _open_area(platform: Platform) -> PrivateArea:
    area = PrivateArea(platform.vault, SettingsStore(platform.engine), platform.store)
    await area.set_pin(OWNER, PIN)
    return area


async def test_every_lock_hook_runs_when_one_fails(
    platform: Platform, caplog: pytest.LogCaptureFixture
):
    area = await _open_area(platform)
    open_when_called: list[bool] = []

    async def broken() -> None:
        raise RuntimeError("no database")

    async def files() -> None:
        open_when_called.append(area.is_unlocked())

    area.before_relock(broken)
    area.before_relock(files)
    await area.relock()

    assert open_when_called == [True]
    assert not area.is_unlocked()
    assert "private area about to lock: a listener failed" in caplog.text


async def test_a_lock_hook_that_hangs_does_not_hold_the_area_open(
    platform: Platform, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(private_area, "_BEFORE_RELOCK_S", 0.01)
    area = await _open_area(platform)

    async def hangs() -> None:
        _ = await asyncio.Event().wait()

    area.before_relock(hangs)
    await asyncio.wait_for(area.relock(), 1)
    assert not area.is_unlocked()


async def test_filing_a_thread_tells_every_listener_and_still_fails(platform: Platform):
    chat = await platform.store.create_conversation(OWNER)
    told: list[tuple[set[str], bool]] = []

    def broken(_ids: set[str], _private: bool) -> None:
        raise RuntimeError("could not file the folder")

    platform.store.on_privacy(broken)
    platform.store.on_privacy(lambda ids, private: told.append((ids, private)))

    with pytest.raises(RuntimeError, match="could not file the folder"):
        _ = await platform.store.set_private(chat, True)
    assert told == [({chat}, True)]


async def test_a_level_change_tells_every_listener_and_still_fails(platform: Platform):
    chat = await platform.store.create_conversation(OWNER, permission="full")
    told: list[tuple[str, str]] = []

    def broken(_id: str, _level: str) -> None:
        raise RuntimeError("the gate stayed open")

    platform.store.on_level_change(broken)
    platform.store.on_level_change(lambda chat_id, level: told.append((chat_id, level)))

    with pytest.raises(RuntimeError, match="the gate stayed open"):
        _ = await platform.store.set_permission_level(chat, "plan")
    assert told == [(chat, "plan")]


async def test_recording_an_upload_tells_every_listener_and_still_fails(platform: Platform):
    chat = await platform.store.create_conversation(OWNER)
    told: list[tuple[str, set[str]]] = []
    turn: list[ModelMessage] = [ModelRequest(parts=[UserPromptPart("look")])]

    def broken(_id: str, _uploads: set[str]) -> None:
        raise RuntimeError("not settled")

    platform.store.on_attached(broken)
    platform.store.on_attached(lambda chat_id, uploads: told.append((chat_id, uploads)))

    with pytest.raises(RuntimeError, match="not settled"):
        _ = platform.store.record(chat, turn, attachment_ids=["upload"])
    assert told == [(chat, {"upload"})]


async def test_a_vault_lock_drops_the_notifications_a_subscriber_has_not_read(tmp_path: Path):
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    service = NotificationService(engine, vault)
    await service.start()
    try:
        _ = await service.notify(OWNER, "system", "first")
        events = service.subscribe()
        assert (await anext(events)).notification.title == "first"
        _ = await service.notify(OWNER, "system", "SECRET-TITLE")
        await service.flush()

        vault.lock()

        assert [event async for event in events] == []
        assert service.subscriber_count == 0

        again = service.subscribe()
        waiting = asyncio.ensure_future(anext(again))
        await asyncio.sleep(0)
        assert service.subscriber_count == 1 and not waiting.done()
        _ = waiting.cancel()
    finally:
        await service.stop()


async def test_settling_a_library_lets_the_rewrites_in_flight_land():
    written: list[str] = []

    async def write(owner_id: str) -> None:
        await asyncio.sleep(0.01)
        written.append(owner_id)

    library = LibraryWriter("skills", write)
    library.changed(OWNER)
    library.changed(OWNER)
    await library.settle()
    assert written == [OWNER, OWNER]
