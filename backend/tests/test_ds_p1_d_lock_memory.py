"""Nothing decrypted stays in process memory once the workspace locks."""

from __future__ import annotations

import asyncio
import gc
import weakref
from pathlib import Path

import pytest
from pydantic_ai import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart

from routes.deps import OPERATOR_ID, app_state
from services.conversations import usage
from services.pricing import Cost
from services.projects.own_git import OwnGits

from ._helpers import client_app


def _turn() -> list[ModelMessage]:
    return [
        ModelRequest(parts=[UserPromptPart(content="SECRET-PROMPT")]),
        ModelResponse(parts=[TextPart(content="SECRET-ANSWER")], model_name="m"),
    ]


async def test_a_lock_empties_the_stores_that_held_decrypted_data(tmp_path: Path):
    async with client_app(auth_enabled=True, passphrase=None, home=tmp_path) as (client, app):
        assert (await client.post("/setup", json={"password": "correct horse"})).status_code == 200
        state = app_state(app)
        store = state.conversations
        notifications = state.notifications
        thread = await store.create_conversation(OPERATOR_ID)
        _ = store.record(thread, _turn())
        doomed = await store.create_conversation(OPERATOR_ID, private=True)
        await store.delete_conversation(doomed)
        note = await notifications.notify(
            OPERATOR_ID, "system", "SECRET-TITLE", "SECRET-BODY", conversation_id=thread
        )
        await store.flush()
        await notifications.flush()
        assert store.cached_ids == [thread] and store.deleted_private_ids == {doomed}

        assert (await client.post("/auth/lock")).status_code == 200

        assert store.cached_ids == []
        assert store.deleted_private_ids == set()
        assert not notifications.holds(note.id)
        # The stream replays its ring buffer before it waits, so silence means an empty one.
        events = notifications.subscribe()
        with pytest.raises(TimeoutError):
            _ = await asyncio.wait_for(anext(events), 0.1)


async def test_a_lock_forgets_every_priced_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    priced: list[str | None] = []

    def counting(_usage: object, model: str | None, *_rest: object) -> Cost | None:
        priced.append(model)
        return None

    monkeypatch.setattr(usage, "price_usage", counting)
    async with client_app(auth_enabled=True, passphrase=None, home=tmp_path) as (client, _app):
        assert (await client.post("/setup", json={"password": "correct horse"})).status_code == 200
        response = ModelResponse(parts=[TextPart(content="SECRET-ANSWER")], model_name="m")
        _ = usage.response_cost(response)
        _ = usage.response_cost(response)
        assert len(priced) == 1

        assert (await client.post("/auth/lock")).status_code == 200

        _ = usage.response_cost(response)
        assert len(priced) == 2


def test_pricing_holds_no_response_alive():
    response = ModelResponse(parts=[TextPart(content="SECRET-ANSWER")], model_name="m")
    held = weakref.ref(response)
    _ = usage.response_cost(response)
    del response
    _ = gc.collect()
    assert held() is None


def test_releasing_the_git_records_forgets_the_project_paths(tmp_path: Path):
    records = OwnGits()
    records.persist_at(tmp_path / "own-gits.json")
    _ = records.record(tmp_path)

    records.persist_at(None)

    assert records.recorded(tmp_path) is None
    assert not records.intact(tmp_path)
    records.persist_at(tmp_path / "own-gits.json")
    assert records.recorded(tmp_path) is not None
    assert records.intact(tmp_path)
