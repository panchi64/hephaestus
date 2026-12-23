"""The thread list read off each row's own columns: the same as working it out from the message
rows, after every write that moves it."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic_ai import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from sqlmodel import Session, col, select, update

from core.db import init_db, make_engine, read_session
from core.vault import Vault, VaultLocked
from models.conversation import Conversation, Message
from routes.deps import OPERATOR_ID, app_state
from services.conversations import ConversationStore
from services.conversations.list_columns import StoredMessages, read_messages

from ._helpers import client_app
from .test_backup_routes import SECRET, send_backup
from .test_backup_threads import branched_thread, host

OWNER = "operator"

type Shown = tuple[int, str | None]


async def _store(tmp_path: Path) -> ConversationStore:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    store = ConversationStore(engine, vault)
    await store.start()
    return store


def _ask(text: str) -> ModelRequest:
    return ModelRequest(parts=[UserPromptPart(text)])


def _answer(text: str) -> ModelResponse:
    return ModelResponse(parts=[TextPart(text)], model_name="m")


def _turn(prompt: str, answer: str) -> list[ModelMessage]:
    return [_ask(prompt), _answer(answer)]


def _row(store: ConversationStore, cid: str) -> Conversation:
    with read_session(store.engine) as session:
        return session.get_one(Conversation, cid)


def _worked_out(store: ConversationStore, cid: str) -> Shown:
    """The count and preview, spelled out from every message row."""
    with read_session(store.engine) as session:
        texts = session.exec(
            select(Message.text).where(Message.conversation_id == cid).order_by(col(Message.seq))
        ).all()
    newest = store.vault.decrypt_str(texts[-1]).strip() if texts else ""
    return len(texts), newest[:140] or None


async def _listed(store: ConversationStore, cid: str) -> Shown:
    """The thread as the list shows it while cold, which its own summary has to match."""
    store.evict_cache()
    assert cid not in store.cached_ids
    [row] = [view for view in await store.list_conversations(OWNER) if view.id == cid]
    alone = await store.get_summary(cid, OWNER)
    assert alone is not None
    assert (alone.message_count, alone.preview) == (row.message_count, row.preview)
    return row.message_count, row.preview


def _forget(store: ConversationStore, cid: str) -> None:
    with Session(store.engine) as session:
        _ = session.exec(
            update(Conversation)
            .where(col(Conversation.id) == cid)
            .values(message_count=None, last_preview_enc=None)
        )
        session.commit()


async def _agrees(store: ConversationStore, cid: str) -> Shown:
    """What the list shows from the columns, once it is what the fallback shows too."""
    await store.flush()
    row = _row(store, cid)
    assert row.message_count is not None
    from_columns = await _listed(store, cid)
    _forget(store, cid)
    assert await _listed(store, cid) == from_columns == _worked_out(store, cid)
    with Session(store.engine) as session:
        session.add(session.merge(row))
        session.commit()
    return from_columns


async def test_the_columns_agree_with_the_fallback_after_every_write(tmp_path: Path):
    store = await _store(tmp_path)
    cid = await store.create_conversation(OWNER, "Trip")
    assert await _agrees(store, cid) == (0, None)

    [first, _] = store.record(cid, _turn("where to", "  Lisbon " + "x" * 200))
    assert await _agrees(store, cid) == (2, ("Lisbon " + "x" * 200)[:140])

    [_, second] = store.record(cid, _turn("when", "in May"))
    assert await _agrees(store, cid) == (4, "in May")

    assert await store.regenerate_point(cid, second)
    [third] = store.record(cid, [_answer("in June")])
    assert await _agrees(store, cid) == (5, "in June")
    assert await store.switch_version(cid, third, 0)
    assert await _agrees(store, cid) == (5, "in June")

    assert await store.edit_point(cid, first)
    edited = store.record_prompt(cid, _ask("where to by train"))
    [reply] = store.record(cid, [_answer("Porto")], prompt_id=edited)
    assert await _agrees(store, cid) == (7, "Porto")

    fork = await store.fork(cid, edited, OWNER)
    assert fork is not None
    assert await _agrees(store, fork) == (1, "where to by train")
    assert await _agrees(store, cid) == (7, "Porto")

    plan = await store.compaction_plan(cid)
    assert plan is not None
    checkpoint = store.record_compaction(
        cid,
        summary="A secret summary.",
        through_id=plan.through_id,
        expected_leaf_id=plan.expected_leaf_id,
        reason="manual",
    )
    assert checkpoint is not None
    assert await _agrees(store, cid) == (8, None)

    [prompt] = store.record(cid, [_ask("how long")])
    store.amend_request(cid, prompt, _ask("how long, in days"))
    assert await _agrees(store, cid) == (9, "how long")

    assert await store.rewind(cid, reply)
    assert await _agrees(store, cid) == (9, "how long")

    assert await store.delete_message(cid, prompt)
    count, preview = await _agrees(store, cid)
    assert (count, preview) == (7, "Porto")
    assert await store.delete_message(cid, edited)
    assert await _agrees(store, cid) == (5, "in June")
    assert await store.delete_message(cid, first)
    assert await _agrees(store, cid) == (0, None)


async def test_a_filled_row_is_listed_without_its_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    store = await _store(tmp_path)
    filled = await store.create_conversation(OWNER)
    unfilled = await store.create_conversation(OWNER)
    for cid in (filled, unfilled):
        _ = store.record(cid, _turn("q", f"a {cid}"))
    await store.flush()
    _forget(store, unfilled)
    store.evict_cache()
    asked: list[str] = []
    real = read_messages

    def reading(session: Session, ids: list[str]) -> dict[str, StoredMessages]:
        asked.extend(ids)
        return real(session, ids)

    monkeypatch.setattr("services.conversations.listing.read_messages", reading)

    shown = {view.id: view.preview for view in await store.list_conversations(OWNER)}

    assert shown == {filled: f"a {filled}", unfilled: f"a {unfilled}"}
    assert asked == [unfilled]


async def test_the_stored_preview_is_sealed(tmp_path: Path):
    store = await _store(tmp_path)
    cid = await store.create_conversation(OWNER)
    _ = store.record(cid, _turn("the code is", "heron-42"))
    await store.flush()

    sealed = _row(store, cid).last_preview_enc

    assert sealed is not None and "heron" not in sealed
    assert store.vault.decrypt_str(sealed) == "heron-42"
    store.vault.lock()
    with pytest.raises(VaultLocked):
        _ = store.vault.decrypt_str(sealed)


async def test_a_private_preview_is_never_listed_outside_and_goes_with_the_thread(tmp_path: Path):
    store = await _store(tmp_path)
    cid = await store.create_conversation(OWNER, private=True)
    _ = store.record(cid, _turn("q", "heron-42"))
    await store.flush()
    store.evict_cache()

    assert await store.list_conversations(OWNER, include_private=False) == []

    await store.delete_conversation(cid)
    with read_session(store.engine) as session:
        assert session.exec(select(Conversation)).all() == []


async def test_a_delete_onto_an_unreadable_message_still_lands(tmp_path: Path):
    store = await _store(tmp_path)
    cid = await store.create_conversation(OWNER)
    [_, kept] = store.record(cid, _turn("q", "a"))
    [later, _] = store.record(cid, _turn("q2", "a2"))
    await store.flush()
    with Session(store.engine) as session:
        session.get_one(Message, kept).text = "A" * 64
        session.commit()

    assert await store.delete_message(cid, later)
    await store.flush()

    with read_session(store.engine) as session:
        assert len(session.exec(select(Message)).all()) == 2
    assert _row(store, cid).message_count is None


@pytest.mark.parametrize("filled", [False, True])
async def test_an_unreadable_message_costs_only_its_own_threads_preview(
    tmp_path: Path, filled: bool
):
    store = await _store(tmp_path)
    damaged = await store.create_conversation(OWNER)
    sound = await store.create_conversation(OWNER)
    [_, newest] = store.record(damaged, _turn("q", "a"))
    _ = store.record(sound, _turn("q", "still here"))
    await store.flush()
    with Session(store.engine) as session:
        if filled:
            session.get_one(Conversation, damaged).last_preview_enc = "A" * 64
        else:
            session.get_one(Message, newest).text = "A" * 64
        session.commit()
    if not filled:
        _forget(store, damaged)

    assert await _listed(store, damaged) == (2, None)
    assert await _listed(store, sound) == (2, "still here")


async def test_a_restored_thread_is_worked_out_here(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        with Session(source.engine) as session:
            row = session.get_one(Conversation, cid)
            row.message_count, row.last_preview_enc = 99, source.vault.encrypt_str("stale")
            session.commit()

        report = await target.restore(await source.export())

        assert _row(target.store, cid).message_count is None
        assert await _listed(target.store, cid) == _worked_out(target.store, cid)
        await target.store.fill_unfilled(report.written[Conversation.__name__])
        assert _row(target.store, cid).message_count == len(target.messages(cid))
        assert await _listed(target.store, cid) == _worked_out(target.store, cid)


async def test_an_import_leaves_its_threads_filled():
    async with client_app() as (client, app):
        store = app_state(app).conversations
        cid = await store.create_conversation(OPERATOR_ID)
        _ = store.record(cid, _turn("q", "back again"))
        await store.flush()
        saved = await client.post("/backup/export", json={"secret": SECRET})
        assert saved.status_code == 200
        await store.delete_conversation(cid)

        response = await send_backup(client, saved.content)

        assert response.status_code == 200
        assert _row(store, cid).message_count == 2
        assert await _listed(store, cid) == (2, "back again")
