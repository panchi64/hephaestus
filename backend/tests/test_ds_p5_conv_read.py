"""Reading a branched, folded thread: what the detail says on every branch, and how much of the
tree it walks and decrypts to say it."""

from __future__ import annotations

import base64
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from cryptography.exceptions import InvalidTag
from pydantic import JsonValue
from pydantic_ai import ModelMessage, ModelRequest, ModelResponse
from pydantic_ai.messages import TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.usage import RequestUsage
from sqlalchemy import update
from sqlmodel import Session, col, select

from core.db import init_db, make_engine
from core.vault import Vault, VaultLocked
from models.conversation import Conversation, Message
from routes.deps import OPERATOR_ID, app_state
from runs.timings import ResponseTiming
from services.conversations import ConversationStore
from services.conversations.tree import Tree

from ._helpers import client_app
from ._json import arr, json_body, obj, s

_WHEN = datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)


def _ask(text: str) -> ModelRequest:
    return ModelRequest(parts=[UserPromptPart(text, timestamp=_WHEN)])


def _answer(text: str, *, tokens: int, tool: str | None = None) -> ModelResponse:
    call = [ToolCallPart("lookup", {"q": tool}, tool_call_id=tool)] if tool else []
    return ModelResponse(
        parts=[TextPart(text), *call],
        usage=RequestUsage(input_tokens=tokens, output_tokens=10, cache_read_tokens=5),
        model_name=f"model-{tokens}",
        timestamp=_WHEN,
    )


def _tool_turn(prompt: str, answer: str, *, tokens: int) -> list[ModelMessage]:
    returned = ToolReturnPart("lookup", "found", tool_call_id=f"call-{tokens}", timestamp=_WHEN)
    return [
        _ask(prompt),
        _answer("looking", tokens=tokens, tool=f"call-{tokens}"),
        ModelRequest(parts=[returned]),
        _answer(answer, tokens=tokens + 1),
    ]


def _timed(count: int) -> list[ResponseTiming]:
    return [ResponseTiming(llm_ms=100 + n, ttft_ms=10 + n, tool_ms=n) for n in range(count)]


@dataclass(frozen=True)
class Branched:
    """The ids that name each turn of the thread :func:`branched_thread` records."""

    id: str
    edited: str
    folded_answer: str
    regenerated: str


async def branched_thread(store: ConversationStore) -> Branched:
    """A thread with an edited prompt, a regenerated answer, a fold, and a regenerate after it.

    q0 a0(tool) ┬ q1 a1
                └ q1' ┬ a1'
                      └ a1'' [fold] q2 ┬ a2(tool)
                                       └ a2'
    """
    cid = await store.create_conversation(OPERATOR_ID, title="Branched")
    _ = store.record(cid, _tool_turn("q0", "a0", tokens=1000), timings=_timed(2))
    [q1, _] = store.record(cid, [_ask("q1"), _answer("a1", tokens=1100)], timings=_timed(1))
    assert await store.edit_point(cid, q1)
    [edited, a1b] = store.record(cid, [_ask("q1'"), _answer("a1'", tokens=1200)])
    assert await store.regenerate_point(cid, a1b)
    [a1c] = store.record(cid, [_answer("a1''", tokens=1300)], timings=_timed(1))
    plan = await store.compaction_plan(cid)
    assert plan is not None
    fold = store.record_compaction(
        cid,
        summary="## Goal\nship",
        through_id=plan.through_id,
        expected_leaf_id=plan.expected_leaf_id,
        reason="manual",
    )
    assert fold is not None
    [_, a2, *_] = store.record(cid, _tool_turn("q2", "a2", tokens=400), timings=_timed(2))
    assert await store.regenerate_point(cid, a2)
    [a2b] = store.record(cid, [_answer("a2'", tokens=500)], timings=_timed(1))
    await store.flush()
    return Branched(id=cid, edited=edited, folded_answer=a1c, regenerated=a2b)


async def _store(tmp_path: Path) -> ConversationStore:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    store = ConversationStore(engine, vault)
    await store.start()
    return store


class Opened:
    """The message ids whose stored blobs have been decrypted, in order."""

    def __init__(self, store: ConversationStore, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ids: list[str] = []
        with Session(store.engine) as session:
            rows = session.exec(select(Message)).all()
            self._by_blob: dict[str, str] = {row.blob: row.id for row in rows}
        decrypt = store.vault.decrypt_str

        def counting(token: str) -> str:
            if (message_id := self._by_blob.get(token)) is not None:
                self.ids.append(message_id)
            return decrypt(token)

        monkeypatch.setattr(store.vault, "decrypt_str", counting)


def count_walks(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """The leaf of every path walked from now on."""
    walked: list[str | None] = []
    real = Tree.path_to

    def counting(self: Tree, leaf_id: str | None) -> list[object]:
        walked.append(leaf_id)
        return [*real(self, leaf_id)]

    monkeypatch.setattr(Tree, "path_to", counting)
    return walked


def _corrupt(store: ConversationStore, *message_ids: str) -> None:
    with Session(store.engine) as session:
        _ = session.exec(
            update(Message)
            .where(col(Message.id).in_(message_ids))
            .values(blob=base64.b64encode(bytes(64)).decode())
        )
        session.commit()


def _ids_where(store: ConversationStore, wanted: Callable[[Message], bool]) -> set[str]:
    with Session(store.engine) as session:
        return {row.id for row in session.exec(select(Message)).all() if wanted(row)}


async def _detail(client: httpx2.AsyncClient, cid: str) -> dict[str, JsonValue]:
    response = await client.get(f"/conversations/{cid}")
    assert response.status_code == 200
    return json_body(response)


def _turns(detail: dict[str, JsonValue]) -> list[tuple[str, str, JsonValue, JsonValue]]:
    turns = [obj(m) for m in arr(detail["messages"])]
    return [(s(t["role"]), s(t["content"]), t["version_index"], t["version_count"]) for t in turns]


class TestTheDetail:
    async def test_says_the_same_cold_as_warm_on_every_branch(self):
        async with client_app() as (client, app):
            store = app_state(app).conversations
            thread = await branched_thread(store)

            warm = await _detail(client, thread.id)
            turns = _turns(warm)
            assert [(role, index, count) for role, _, index, count in turns] == [
                ("user", 0, 1),
                ("assistant", 0, 1),
                ("user", 1, 2),
                ("assistant", 1, 2),
                ("compaction", 0, 1),
                ("user", 0, 1),
                ("assistant", 1, 2),
            ]
            stats = obj(warm["stats"])
            # Three responses before the fold and the regenerated answer after it.
            assert (stats["turns"], stats["steps"], stats["tool_calls"]) == (3, 4, 1)
            assert stats["input_tokens"] == 1000 + 1001 + 1300 + 500
            assert (stats["llm_ms"], stats["ttft_samples"]) == (100 + 101 + 100 + 100, 4)
            assert stats["context_used"] == 510

            store.evict_cache()
            assert (await _detail(client, thread.id))["messages"] == warm["messages"]

            for message_id, expected in ((thread.regenerated, 401), (thread.edited, 1100)):
                switched = await client.post(
                    f"/conversations/{thread.id}/messages/{message_id}/version", json={"index": 0}
                )
                assert switched.status_code == 200
                there = json_body(switched)
                assert obj(there["stats"])["context_used"] == expected + 10
                await store.flush()
                store.evict_cache()
                cold = await _detail(client, thread.id)
                assert (cold["messages"], cold["stats"]) == (there["messages"], there["stats"])

    async def test_walks_the_active_path_once(self, monkeypatch: pytest.MonkeyPatch):
        async with client_app() as (client, app):
            store = app_state(app).conversations
            thread = await branched_thread(store)
            store.evict_cache()
            _ = await store.tree(thread.id)
            walked = count_walks(monkeypatch)
            _ = await _detail(client, thread.id)
            # The listing summary the route checks ownership by counts its own.
            assert walked == [thread.regenerated] * 2


class TestOpeningMessages:
    async def test_a_cold_read_opens_only_the_branch_it_shows(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        async with client_app() as (client, app):
            store = app_state(app).conversations
            thread = await branched_thread(store)
            path = {node.id for node in (await store.tree(thread.id)).active_path()}
            every = _ids_where(store, lambda _row: True)
            store.evict_cache()
            opened = Opened(store, monkeypatch)

            _ = await _detail(client, thread.id)
            _ = await _detail(client, thread.id)
            assert sorted(opened.ids) == sorted(path)
            assert len(path) < len(every)

    async def test_a_folded_thread_replays_without_opening_what_it_folded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        store = await _store(tmp_path)
        thread = await branched_thread(store)
        store.evict_cache()
        opened = Opened(store, monkeypatch)
        replay = await store.model_history(thread.id)
        assert len(replay) == len(set(opened.ids)) == len(opened.ids) == 3

    async def test_a_closed_message_cannot_be_opened_once_the_vault_locks(self, tmp_path: Path):
        store = await _store(tmp_path)
        thread = await branched_thread(store)
        store.evict_cache()
        tree = await store.tree(thread.id)
        await store.stop()
        assert store.cached_ids == []
        store.vault.lock()
        with pytest.raises(VaultLocked):
            _ = tree.path_to(tree.active_leaf_id)[0].message
        with pytest.raises(VaultLocked):
            _ = await store.tree(thread.id)
        assert store.cached_ids == []


class TestAMessageThatCannotBeOpened:
    async def test_the_newest_answer_fails_the_load_and_caches_nothing(self, tmp_path: Path):
        store = await _store(tmp_path)
        thread = await branched_thread(store)
        store.evict_cache()
        _corrupt(store, thread.regenerated)
        with pytest.raises(InvalidTag):
            _ = await store.tree(thread.id)
        with pytest.raises(InvalidTag):
            _ = store.record(thread.id, [_ask("q3")])
        assert store.cached_ids == []

    async def test_another_branch_fails_the_switch_to_it_and_nothing_else(self, tmp_path: Path):
        store = await _store(tmp_path)
        thread = await branched_thread(store)
        tree = await store.tree(thread.id)
        path = {node.id for node in tree.active_path()}
        store.evict_cache()
        _corrupt(store, *_ids_where(store, lambda row: row.id not in path))

        before = [m.id for m in await store.messages_view(thread.id)]
        with pytest.raises(InvalidTag):
            _ = await store.switch_version(thread.id, thread.regenerated, 0)
        assert [m.id for m in await store.messages_view(thread.id)] == before

    async def test_a_branch_unreadable_below_its_tip_is_not_switched_to(self, tmp_path: Path):
        store = await _store(tmp_path)
        thread = await branched_thread(store)
        original_prompt = (await store.tree(thread.id)).siblings(thread.edited)[0]
        assert original_prompt != thread.edited
        store.evict_cache()
        _corrupt(store, original_prompt)

        before = [m.id for m in await store.messages_view(thread.id)]
        with pytest.raises(InvalidTag):
            _ = await store.switch_version(thread.id, thread.edited, 0)
        await store.flush()
        store.evict_cache()
        assert [m.id for m in await store.messages_view(thread.id)] == before

    async def test_a_checkpoint_does_not_stop_the_next_turn_being_stored(self, tmp_path: Path):
        store = await _store(tmp_path)
        thread = await branched_thread(store)
        store.evict_cache()
        _corrupt(store, *_ids_where(store, lambda row: row.compacted))
        size = len((await store.tree(thread.id)).nodes)

        recorded = store.record(thread.id, [_ask("q3"), _answer("a3", tokens=600)])
        await store.flush()

        assert len(recorded) == 2
        assert len((await store.tree(thread.id)).nodes) == size + 2
        assert set(recorded) <= _ids_where(store, lambda _row: True)

    async def test_a_delete_back_to_it_removes_nothing(self, tmp_path: Path):
        store = await _store(tmp_path)
        thread = await branched_thread(store)
        store.evict_cache()
        _corrupt(store, thread.folded_answer)
        tree = await store.tree(thread.id)
        q2 = tree.nodes[thread.regenerated].parent_id
        assert q2 is not None
        size = len(tree.nodes)
        with pytest.raises(InvalidTag):
            _ = await store.delete_message(thread.id, q2)
        assert (len(tree.nodes), tree.active_leaf_id) == (size, thread.regenerated)

    async def test_a_regenerate_from_it_leaves_the_leaf(self, tmp_path: Path):
        store = await _store(tmp_path)
        thread = await branched_thread(store)
        store.evict_cache()
        _corrupt(store, thread.folded_answer)
        with pytest.raises(InvalidTag):
            _ = await store.regenerate_point(thread.id, thread.regenerated)
        tree = await store.tree(thread.id)
        assert (tree.active_leaf_id, tree.redo) == (thread.regenerated, None)

    async def test_a_fork_past_it_starts_no_thread(self, tmp_path: Path):
        store = await _store(tmp_path)
        thread = await branched_thread(store)
        store.evict_cache()
        _corrupt(store, thread.folded_answer)
        with pytest.raises(InvalidTag):
            _ = await store.fork(thread.id, thread.regenerated, OPERATOR_ID)
        with Session(store.engine) as session:
            assert len(session.exec(select(Conversation)).all()) == 1
