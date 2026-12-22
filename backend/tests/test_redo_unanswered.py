"""A regenerate or an edit that ends with nothing written gives the thread its answer back.

Both move the active leaf before the new turn starts. Left there, the previous answer would
be off the path, and after a regenerate no version switcher would reach it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import NoReturn

import pytest
from fastapi import HTTPException
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

import agent.engine as engine
from agent import build_chat_orchestrator
from core.config import Settings
from core.vault import Vault
from routes.deps import app_state
from runs import Run, RunRegistry, RunStatus
from runs.stop import StopCause
from services.conversations import ConversationStore
from services.conversations.recording import EDIT_UNANSWERED, REGENERATE_UNANSWERED

from ._agent_helpers import make_stores
from ._helpers import client_app, collect_sse_events, patch_model_resolution
from ._json import json_body, s

_REASONS = {
    "cancel": "cancelled by the operator",
    "timeout": "no activity for 1 second",
    "error": "an unexpected error stopped this turn (RuntimeError)",
}


def _answers(text: str) -> Model:
    return TestModel(custom_output_text=text, call_tools=[])


def _silent(asked: asyncio.Event, *, fails: bool = False) -> Model:
    """A model that never writes anything: it hangs, or raises."""

    async def stream(_messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        asked.set()
        if fails:
            raise RuntimeError("model exploded")
        _ = await asyncio.Event().wait()
        yield "unreachable"

    return FunctionModel(stream_function=stream)


class _Thread:
    def __init__(self, store: ConversationStore, vault_dir: Path, conv: str) -> None:
        self.store: ConversationStore = store
        self.vault_dir: Path = vault_dir
        self.conv: str = conv

    @classmethod
    async def open(cls, tmp_path: Path) -> _Thread:
        _, store = await make_stores(tmp_path)
        await store.start()
        return cls(store, tmp_path, await store.create_conversation("operator"))

    def submit(self, reg: RunRegistry, prompt: str | None, model: Model) -> Run:
        orchestrator = build_chat_orchestrator(
            prompt, model=model, categories={}, store=self.store, conversation_id=self.conv
        )
        return reg.submit(
            kind="chat",
            owner_id="operator",
            orchestrator=orchestrator,
            conversation_id=self.conv,
        )

    async def ask(self, prompt: str | None, answer: str) -> None:
        await self.submit(RunRegistry(), prompt, _answers(answer)).wait()

    async def ends_unanswered(self, prompt: str | None, ending: str) -> None:
        asked = asyncio.Event()
        reg = RunRegistry(inactivity_timeout_s=0.1 if ending == "timeout" else None)
        run = self.submit(reg, prompt, _silent(asked, fails=ending == "error"))
        if ending == "cancel":
            _ = await asyncio.wait_for(asked.wait(), 5)
            assert await reg.cancel(run.id, cause=StopCause.operator) is True
        await run.wait()

    async def ids(self) -> list[str]:
        return [v.id for v in await self.store.messages_view(self.conv)]

    async def shown(self) -> list[tuple[str, str | None]]:
        return [(v.content, v.blocked_reason) for v in await self.store.messages_view(self.conv)]

    async def reload(self) -> None:
        await self.store.stop()
        vault = Vault(self.vault_dir / "keyfile.json")
        _ = await vault.unlock("pw")
        self.store = ConversationStore(self.store.engine, vault)
        await self.store.start()


@pytest.fixture(autouse=True)
def _no_first_token_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    # The first-token bound keeps the inactivity clock off while the model is silent.
    monkeypatch.setattr(engine, "get_settings", lambda: Settings(first_token_timeout_s=None))


@pytest.mark.parametrize("ending", list(_REASONS))
async def test_an_unanswered_regenerate_returns_to_the_answer(tmp_path: Path, ending: str) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q1", "a1")
    await thread.ask("q2", "a2")
    before = await thread.ids()

    assert await thread.store.regenerate_point(thread.conv, before[1])
    await thread.ends_unanswered(None, ending)

    note = REGENERATE_UNANSWERED.format(reason=_REASONS[ending])
    kept = [("q1", None), ("a1", note), ("q2", None), ("a2", None)]
    assert await thread.ids() == before
    assert await thread.shown() == kept
    await thread.reload()
    assert await thread.ids() == before
    assert await thread.shown() == kept
    await thread.store.stop()


async def test_it_returns_to_the_version_that_was_open(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q", "first")
    [_, first] = await thread.ids()
    assert await thread.store.regenerate_point(thread.conv, first)
    await thread.ask(None, "second")
    [_, second] = await thread.ids()
    assert await thread.store.switch_version(thread.conv, second, 0)

    assert await thread.store.regenerate_point(thread.conv, first)
    await thread.ends_unanswered(None, "cancel")

    view = (await thread.store.messages_view(thread.conv))[-1]
    assert (view.content, view.version_index, view.version_count) == ("first", 0, 2)
    await thread.store.stop()


@pytest.mark.parametrize("ending", list(_REASONS))
async def test_an_unanswered_edit_returns_and_keeps_the_new_text(
    tmp_path: Path, ending: str
) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q", "a")
    before = await thread.ids()

    assert await thread.store.edit_point(thread.conv, before[0])
    await thread.ends_unanswered("q, reworded", ending)

    await thread.reload()
    assert await thread.ids() == before
    reason = _REASONS[ending]
    assert await thread.shown() == [("q", EDIT_UNANSWERED.format(reason=reason)), ("a", None)]

    # The reworded prompt is the other version, marked as any prompt left unanswered.
    assert await thread.store.switch_version(thread.conv, before[0], 1)
    assert await thread.shown() == [("q, reworded", reason)]
    await thread.store.stop()


async def test_an_edit_of_a_prompt_never_answered_stays_on_the_new_text(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ends_unanswered("q", "cancel")
    [asked] = await thread.ids()

    assert await thread.store.edit_point(thread.conv, asked)
    await thread.ends_unanswered("q, reworded", "cancel")

    assert await thread.shown() == [("q, reworded", _REASONS["cancel"])]
    await thread.store.stop()


async def test_an_answered_redo_leaves_nothing_to_return_to(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q", "first")
    assert await thread.store.regenerate_point(thread.conv, (await thread.ids())[1])
    await thread.ask(None, "second")
    await thread.ends_unanswered("next", "cancel")

    assert await thread.shown() == [
        ("q", None),
        ("second", None),
        ("next", _REASONS["cancel"]),
    ]
    await thread.store.stop()


async def test_a_failure_before_the_model_is_asked_returns_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q", "a")
    before = await thread.ids()
    assert await thread.store.regenerate_point(thread.conv, before[1])

    async def broken(_conversation_id: str) -> NoReturn:
        raise RuntimeError("history unreadable")

    with monkeypatch.context() as patched:
        patched.setattr(thread.store, "model_history", broken)
        await thread.submit(RunRegistry(), None, _answers("unused")).wait()

    note = REGENERATE_UNANSWERED.format(reason=_REASONS["error"])
    assert await thread.shown() == [("q", None), ("a", note)]
    await thread.store.stop()


async def test_an_answered_regenerate_clears_the_note_of_the_one_before(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q", "first")
    [_, first] = await thread.ids()
    assert await thread.store.regenerate_point(thread.conv, first)
    await thread.ends_unanswered(None, "cancel")
    assert await thread.store.regenerate_point(thread.conv, first)
    await thread.ask(None, "second")

    [_, second] = await thread.ids()
    assert await thread.store.switch_version(thread.conv, second, 0)
    assert await thread.shown() == [("q", None), ("first", None)]
    await thread.reload()
    assert await thread.shown() == [("q", None), ("first", None)]
    await thread.store.stop()


async def test_an_answered_edit_clears_the_notes_of_the_turn_it_changed(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q", "a")
    [asked, answer] = await thread.ids()
    assert await thread.store.regenerate_point(thread.conv, answer)
    await thread.ends_unanswered(None, "cancel")
    assert await thread.store.edit_point(thread.conv, asked)
    await thread.ends_unanswered("q, reworded", "cancel")
    assert None not in [reason for _, reason in await thread.shown()]

    assert await thread.store.edit_point(thread.conv, asked)
    await thread.ask("q, again", "b")
    [again, _] = await thread.ids()
    assert await thread.store.switch_version(thread.conv, again, 0)
    assert await thread.shown() == [("q", None), ("a", None)]
    # The version nobody answered says so still.
    assert await thread.store.switch_version(thread.conv, asked, 1)
    assert await thread.shown() == [("q, reworded", _REASONS["cancel"])]
    await thread.store.stop()


async def test_a_second_failed_regenerate_gives_its_own_reason(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q", "a")
    [_, answer] = await thread.ids()
    for ending in ("cancel", "error"):
        assert await thread.store.regenerate_point(thread.conv, answer)
        await thread.ends_unanswered(None, ending)

    note = REGENERATE_UNANSWERED.format(reason=_REASONS["error"])
    assert await thread.shown() == [("q", None), ("a", note)]
    await thread.reload()
    assert await thread.shown() == [("q", None), ("a", note)]
    await thread.store.stop()


@pytest.mark.parametrize("prompt", ["q, reworded", None])
async def test_a_crash_before_the_answer_leaves_the_previous_one_open(
    tmp_path: Path, prompt: str | None
) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q", "a")
    before = await thread.ids()
    if prompt is None:
        assert await thread.store.regenerate_point(thread.conv, before[1])
    else:
        assert await thread.store.edit_point(thread.conv, before[0])
    asked = asyncio.Event()
    reg = RunRegistry()
    run = thread.submit(reg, prompt, _silent(asked))
    _ = await asyncio.wait_for(asked.wait(), 5)
    await thread.store.flush()

    # The next process, with the run gone and nothing said about its end.
    await thread.reload()
    assert await thread.shown() == [("q", None), ("a", None)]
    if prompt is not None:
        assert await thread.store.switch_version(thread.conv, before[0], 1)
        assert await thread.shown() == [(prompt, None)]
    await thread.store.stop()
    _ = await reg.cancel(run.id)
    await run.wait()


@pytest.mark.parametrize("resumed", [False, True])
async def test_a_parked_redo_stores_the_leaf_it_moved_until_it_resumes(
    tmp_path: Path, resumed: bool
) -> None:
    thread = await _Thread.open(tmp_path)
    await thread.ask("q", "a")
    before = await thread.ids()
    assert await thread.store.regenerate_point(thread.conv, before[1])
    thread.store.store_parked_leaf(thread.conv, parked=True)
    if resumed:
        thread.store.store_parked_leaf(thread.conv, parked=False)
    await thread.store.flush()

    await thread.reload()
    assert await thread.ids() == (before if resumed else before[:1])
    await thread.store.stop()


async def test_a_redo_under_way_keeps_its_thread_cached(tmp_path: Path) -> None:
    engine, vault = (await make_stores(tmp_path))[1].engine, Vault(tmp_path / "keyfile.json")
    _ = await vault.unlock("pw")
    store = ConversationStore(engine, vault, max_cached_conversations=1)
    await store.start()
    conv = await store.create_conversation("operator")
    asked, answer = store.record(
        conv, [ModelRequest(parts=[UserPromptPart("q")]), ModelResponse(parts=[TextPart("a")])]
    )
    assert await store.regenerate_point(conv, answer)
    await store.flush()
    _ = await store.create_conversation("operator")

    [again] = store.record(conv, [ModelResponse(parts=[TextPart("b")])], prompt_id=asked)
    assert (await store.tree(conv)).siblings(answer) == [answer, again]
    await store.stop()


@pytest.mark.parametrize("path", ["regenerate", "edit"])
async def test_a_stop_while_the_run_waits_for_a_slot(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    patch_model_resolution(monkeypatch)
    async with client_app() as (client, app):
        sent = json_body(await client.post("/chat", json={"prompt": "q"}))
        _ = await collect_sse_events(client, s(sent["run_id"]))
        conv = s(sent["conversation_id"])
        state = app_state(app)
        store, runs = state.conversations, state.runs
        before = [v.id for v in await store.messages_view(conv)]
        upload = await client.post("/uploads", files={"file": ("a.txt", b"plain", "text/plain")})
        file_id = s(json_body(upload)["id"])

        async def holds_a_slot(_run: Run) -> None:
            _ = await asyncio.Event().wait()

        ahead: list[Run] = []
        while not ahead or ahead[-1].status is RunStatus.running:
            ahead.append(
                runs.submit(kind="chat", owner_id="operator", orchestrator=holds_a_slot)
            )
            await asyncio.sleep(0.01)
        body: dict[str, object] = {"conversation_id": conv, "message_id": before[1]}
        if path == "edit":
            body |= {"message_id": before[0], "prompt": "reworded", "attachment_ids": [file_id]}
        run = runs.get(s(json_body(await client.post(f"/chat/{path}", json=body))["run_id"]))
        assert run is not None
        assert run.status is RunStatus.queued
        assert (await client.post(f"/runs/{run.id}/cancel")).is_success
        await run.wait()

        assert [v.id for v in await store.messages_view(conv)] == before
        if path == "edit":
            assert await store.switch_version(conv, before[0], 1)
            [view] = await store.messages_view(conv)
            assert (view.content, view.attachment_ids) == ("reworded", [file_id])


@pytest.mark.parametrize("path", ["regenerate", "edit"])
async def test_a_redo_that_cannot_be_submitted_moves_nothing(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    patch_model_resolution(monkeypatch)
    async with client_app() as (client, app):
        sent = json_body(await client.post("/chat", json={"prompt": "q"}))
        _ = await collect_sse_events(client, s(sent["run_id"]))
        conv = s(sent["conversation_id"])
        store = app_state(app).conversations
        before = [v.id for v in await store.messages_view(conv)]

        async def refuse(*_args: object, **_kwargs: object) -> NoReturn:
            raise HTTPException(status_code=503, detail="no model")

        monkeypatch.setattr("routes.chat.send.submit_turn", refuse)
        body = {"conversation_id": conv, "message_id": before[path == "regenerate"], "prompt": "x"}
        if path == "regenerate":
            del body["prompt"]
        assert (await client.post(f"/chat/{path}", json=body)).status_code == 503
        assert [v.id for v in await store.messages_view(conv)] == before
