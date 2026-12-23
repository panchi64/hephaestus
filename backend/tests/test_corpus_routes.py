"""The /corpus REST surface + the agent corpus.retrieve tool, over a booted app."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import cast

import httpx2
import pytest
from pydantic import JsonValue
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)

from routes.deps import app_state
from services.endpoint_spec import EndpointSpec

from ._helpers import client_app
from ._json import json_body, json_list, n, obj, s
from .test_conversation_search import FakeEmbedder


async def _wait_indexed(
    client: httpx2.AsyncClient, source_id: str, *, timeout: float = 5.0
) -> dict[str, JsonValue]:
    """Poll the source list until the folder leaves the indexing state (the crawl
    drains on a background worker, so the POST returns before it finishes)."""
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        sources = json_list(await client.get("/corpus/sources"))
        row = next((obj(src) for src in sources if obj(src)["id"] == source_id), None)
        if row and row["status"] != "indexing":
            return row
        await asyncio.sleep(0.05)
    raise AssertionError("folder never finished indexing")


async def test_folder_lifecycle_and_sources_list():
    with tempfile.TemporaryDirectory() as tmp:
        _ = (Path(tmp) / "note.txt").write_text("the operator keeps a pet cat")
        async with client_app() as (client, _app):
            # Stub surfaces are listed from day one (memory + conversations + stubs).
            sources = json_list(await client.get("/corpus/sources"))
            ids = {s(obj(src)["id"]) for src in sources}
            assert {"surf-memory", "surf-uploads"} <= ids

            created = await client.post("/corpus/folders", json={"path": tmp})
            assert created.status_code == 201
            source = json_body(created)
            assert source["kind"] == "folder"
            assert source["label"] == tmp
            assert source["icon"] == "archive"

            source_id = s(source["id"])
            row = await _wait_indexed(client, source_id)
            assert row["status"] == "indexed"
            assert row["docCount"] == 1  # one text file crawled

            # Stats reflects the index.
            stats = json_body(await client.get("/corpus/stats"))
            assert stats["totalDocs"] == 1
            assert n(stats["totalCollections"]) >= 1
            assert "embeddingModel" in stats and "dims" in stats

            # Reindex + rebuild are accepted (202).
            assert (await client.post(f"/corpus/sources/{source_id}/reindex")).status_code == 202
            assert (await client.post(f"/corpus/sources/{source_id}/rebuild")).status_code == 202
            _ = await _wait_indexed(client, source_id)

            # Delete removes the folder and its chunks.
            assert (await client.delete(f"/corpus/folders/{source_id}")).status_code == 204
            sources = json_list(await client.get("/corpus/sources"))
            assert source_id not in {s(obj(src)["id"]) for src in sources}


async def test_sources_report_real_counts_and_where_each_is_managed():
    async with client_app() as (client, app):
        _ = await app_state(app).memory.remember("operator", "the boiler code is 4471")
        _ = await app_state(app).conversations.create_conversation("operator")
        rows = {
            s(obj(row)["id"]): obj(row) for row in json_list(await client.get("/corpus/sources"))
        }
        stats = json_body(await client.get("/corpus/stats"))

    memory, threads, uploads = (
        rows[key] for key in ("surf-memory", "surf-conversations", "surf-uploads")
    )
    assert (memory["docCount"], memory["status"]) == (1, "indexed")
    assert (memory["href"], memory["settingsSection"]) == (None, "memory")
    assert (threads["label"], threads["docCount"]) == ("Threads", 1)
    assert (threads["href"], threads["settingsSection"]) == ("/chat", None)
    assert (uploads["docCount"], uploads["status"]) == (0, "empty")
    assert (uploads["href"], uploads["settingsSection"]) == (None, None)
    assert "storeSize" not in stats
    assert {key for key, row in rows.items() if row["reindexable"]} == {
        "surf-memory",
        "surf-conversations",
        "surf-uploads",
    }


async def test_a_reindex_counts_private_messages_only_while_the_area_is_open():
    async with client_app() as (client, app):
        store = app_state(app).conversations
        area = app_state(app).private_area
        await area.set_pin("operator", "4821")
        plain = await store.create_conversation("operator")
        hidden = await store.create_conversation("operator", private=True)
        degraded = store.embedder
        turn: list[ModelMessage] = [
            ModelRequest(parts=[UserPromptPart(content="the cat")]),
            ModelResponse(parts=[TextPart(content="a feline")], model_name="m"),
        ]

        async def reindexed(*threads: str) -> JsonValue:
            store.embedder = degraded
            for thread in threads:
                _ = store.record(thread, turn)
            await store.flush()
            store.embedder = FakeEmbedder()
            response = await client.post("/corpus/sources/surf-conversations/reindex")
            return json_body(response)["embedded"]

        area.lock()
        assert await reindexed(plain, hidden) == 2
        assert await reindexed(hidden) == 0
        assert await store.reindex_embeddings("operator") == 0  # nothing was left behind

        assert await area.unlock("operator", "4821")
        assert await reindexed(plain, hidden) == 4


async def test_a_private_vector_gives_no_dimension_while_the_area_is_locked(
    monkeypatch: pytest.MonkeyPatch,
):
    async with client_app() as (client, app):
        store = app_state(app).conversations
        area = app_state(app).private_area
        await area.set_pin("operator", "4821")

        async def bound(_owner_id: str) -> EndpointSpec:
            return EndpointSpec(base_url="http://e.local", model="fake-embed", api_key=None)

        monkeypatch.setattr(app_state(app).models, "resolve_embedding_spec", bound)
        store.embedder = FakeEmbedder()
        hidden = await store.create_conversation("operator", private=True)
        _ = store.record(hidden, [ModelRequest(parts=[UserPromptPart(content="the cat")])])
        await store.flush()

        area.lock()
        assert json_body(await client.get("/corpus/stats"))["dims"] is None
        assert await area.unlock("operator", "4821")
        assert json_body(await client.get("/corpus/stats"))["dims"] == 4


async def test_blank_path_is_422_and_unknown_id_404():
    async with client_app() as (client, _app):
        assert (await client.post("/corpus/folders", json={"path": "   "})).status_code == 422
        assert (await client.delete("/corpus/folders/nope")).status_code == 404
        assert (await client.post("/corpus/sources/nope/rebuild")).status_code == 404


async def test_a_search_inside_named_files_reaches_indexed_folder_content():
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    from core.container import ServiceContainer
    from runs import Run, RunStream
    from tools import RunDeps
    from tools.corpus import CorpusPassages
    from tools.platform import platform_toolset

    with tempfile.TemporaryDirectory() as tmp:
        _ = (Path(tmp) / "note.txt").write_text("the secret gate code is 4455")
        async with client_app() as (client, app):
            created = await client.post("/corpus/folders", json={"path": tmp})
            source_id = s(json_body(created)["id"])
            _ = await _wait_indexed(client, source_id)

            corpus = app_state(app).corpus
            run = Run(id="r", kind="chat", owner_id="operator", stream=RunStream())
            deps = RunDeps(
                run=run,
                owner_id="operator",
                caps=ServiceContainer.of(corpus),
                conversation_id="c",
            )
            ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
            search = platform_toolset().tools["search"].function
            found = cast(object, await search(ctx, "gate code", files=[source_id]))
            assert isinstance(found, CorpusPassages)
            assert any("4455" in passage.text for passage in found.passages)
