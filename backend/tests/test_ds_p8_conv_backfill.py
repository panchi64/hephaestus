"""The pass that fills the thread list's columns after unlock."""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from pathlib import Path

import pytest
from pydantic_ai import ModelRequest, ModelResponse, TextPart, UserPromptPart
from sqlmodel import Session, col, func, select, update

from core.db import init_db, make_engine, read_session
from core.vault import Vault
from models.conversation import Conversation, Message
from runs import RunRegistry
from services import thread_list_backfill
from services.conversations import ConversationStore
from services.thread_list_backfill import ThreadListBackfill

OWNER = "operator"
THREADS = 45


async def _unfilled_store(tmp_path: Path, threads: int = THREADS) -> ConversationStore:
    """A store whose rows were all written before the columns existed."""
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    store = ConversationStore(engine, vault)
    await store.start()
    for n in range(threads):
        cid = await store.create_conversation(OWNER)
        prompt = ModelRequest(parts=[UserPromptPart("q")])
        _ = store.record(cid, [prompt, ModelResponse(parts=[TextPart(f"answer {n}")])])
    await store.flush()
    with Session(engine) as session:
        _ = session.exec(update(Conversation).values(message_count=None, last_preview_enc=None))
        session.commit()
    store.evict_cache()
    return store


def _filled(store: ConversationStore) -> int:
    with read_session(store.engine) as session:
        return session.exec(
            select(func.count())
            .select_from(Conversation)
            .where(col(Conversation.message_count).is_not(None))
        ).one()


async def _shown(store: ConversationStore) -> dict[str, tuple[int, str | None]]:
    return {v.id: (v.message_count, v.preview) for v in await store.list_conversations(OWNER)}


async def test_it_fills_every_row_with_what_the_list_already_showed(tmp_path: Path):
    store = await _unfilled_store(tmp_path)
    before = await _shown(store)
    with read_session(store.engine) as session:
        moved = dict(session.exec(select(Conversation.id, Conversation.updated_at)).all())

    backfill = ThreadListBackfill(store, RunRegistry(), OWNER)
    await asyncio.wait_for(backfill.run(), 5)

    assert _filled(store) == THREADS
    assert await _shown(store) == before
    assert len({preview for _, preview in before.values()}) == THREADS
    with read_session(store.engine) as session:
        assert dict(session.exec(select(Conversation.id, Conversation.updated_at)).all()) == moved


async def test_an_unreadable_thread_is_passed_over_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = await _unfilled_store(tmp_path)
    with Session(store.engine) as session:
        broken = session.exec(select(Message).where(col(Message.kind) == "response")).first()
        assert broken is not None
        broken.text = "A" * 64
        session.commit()
    visited: list[str] = []
    real = store.fill_unfilled

    async def filling(ids: Collection[str]) -> None:
        visited.extend(ids)
        await real(ids)

    monkeypatch.setattr(store, "fill_unfilled", filling)

    await asyncio.wait_for(ThreadListBackfill(store, RunRegistry(), OWNER).run(), 5)

    assert _filled(store) == THREADS - 1
    assert len(visited) == len(set(visited)) == THREADS


@pytest.mark.parametrize("mid_batch", [True, False])
async def test_a_lock_ends_the_pass_and_the_next_one_carries_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mid_batch: bool
):
    store = await _unfilled_store(tmp_path)
    real = store.fill_unfilled

    async def locking(ids: Collection[str]) -> None:
        if mid_batch:
            store.vault.lock()
        await real(ids)
        store.vault.lock()

    with monkeypatch.context() as patched:
        patched.setattr(store, "fill_unfilled", locking)
        await asyncio.wait_for(ThreadListBackfill(store, RunRegistry(), OWNER).run(), 5)
    done = _filled(store)
    assert done < THREADS
    assert (done == 0) is mid_batch

    assert await store.vault.unlock("pw")
    await asyncio.wait_for(ThreadListBackfill(store, RunRegistry(), OWNER).run(), 5)
    assert _filled(store) == THREADS


async def test_it_waits_out_a_run_and_stops_while_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(thread_list_backfill, "_BUSY_POLL_S", 0.01)
    store = await _unfilled_store(tmp_path)
    runs = RunRegistry()
    runs.claim("some-thread", OWNER)
    backfill = ThreadListBackfill(store, runs, OWNER)

    await backfill.start()
    await asyncio.sleep(0.1)
    assert _filled(store) == 0
    await asyncio.wait_for(backfill.stop(), 1)
    runs.release("some-thread", OWNER)
    await asyncio.sleep(0.05)
    assert _filled(store) == 0

    runs.claim("some-thread", OWNER)
    await backfill.start()
    runs.release("some-thread", OWNER)
    async with asyncio.timeout(5):
        while _filled(store) < THREADS:
            await asyncio.sleep(0.01)
    await backfill.stop()


async def test_it_yields_to_a_run_that_starts_between_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(thread_list_backfill, "_BUSY_POLL_S", 0.01)
    store = await _unfilled_store(tmp_path)
    runs = RunRegistry()
    real = store.fill_unfilled
    batches: list[int] = []

    async def filling(ids: Collection[str]) -> None:
        await real(ids)
        batches.append(len(ids))
        if len(batches) == 1:
            runs.claim("some-thread", OWNER)

    monkeypatch.setattr(store, "fill_unfilled", filling)
    backfill = ThreadListBackfill(store, runs, OWNER)
    await backfill.start()
    await asyncio.sleep(0.2)
    assert _filled(store) == sum(batches) == batches[0] < THREADS

    runs.release("some-thread", OWNER)
    async with asyncio.timeout(5):
        while _filled(store) < THREADS:
            await asyncio.sleep(0.01)
    await backfill.stop()
