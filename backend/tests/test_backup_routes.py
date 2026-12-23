"""The backup REST surface (`BACKUP-1..2`): export, re-import, and what it reports."""

from __future__ import annotations

import asyncio
import gzip
import json
from io import BytesIO
from typing import override

import httpx2
import pytest
from pydantic_ai import ModelRequest, ModelResponse, TextPart, UserPromptPart
from sqlmodel import select

from core.db import read_session
from core.exceptions import DegradedCapabilityError
from models.conversation import Message
from routes import backup as backup_routes
from routes.deps import OPERATOR_ID, app_state
from runs import Run, RunStatus, RunStream
from services.backup import BackupImportReport, ImportAftercare, envelope
from services.backup.envelope import open_file
from services.conversations import ConversationStore
from services.embeddings import Embedder, EmbeddingBatch, RegistryEmbedder
from services.endpoint_spec import EndpointSpec
from services.registry import ModelRegistry
from tests._helpers import client_app
from tests._json import arr, json_body, json_list, n, obj, parse_json, s

SECRET = "correct horse battery staple"


async def _memory(client: httpx2.AsyncClient, content: str) -> None:
    resp = await client.post("/memory", json={"content": content})
    assert resp.status_code == 201


async def _exported(client: httpx2.AsyncClient) -> bytes:
    response = await client.post("/backup/export", json={"secret": SECRET})
    assert response.status_code == 200
    return response.content


async def send_backup(
    client: httpx2.AsyncClient, saved: bytes, secret: str = SECRET, include: list[str] | None = None
) -> httpx2.Response:
    """Upload a saved file as the page does."""
    data: dict[str, str | list[str]] = {"secret": secret}
    if include is not None:
        data["include"] = include
    return await client.post("/backup/import", data=data, files={"file": ("backup.json", saved)})


async def test_manifest_is_null_until_the_first_export():
    async with client_app() as (client, _):
        assert parse_json((await client.get("/backup/manifest")).content) is None

        saved = await _exported(client)

        manifest = parse_json((await client.get("/backup/manifest")).content)
        # The same instant, as the page and the file each spell it.
        assert s(obj(manifest)["createdAt"]).rstrip("Z") == s(
            obj(parse_json(saved))["created_at"]
        ).removesuffix("+00:00")


async def test_the_export_is_the_file_itself():
    async with client_app() as (client, _):
        await _memory(client, "Deploys go out on Thursdays")
        response = await client.post("/backup/export", json={"secret": SECRET})

        assert obj(parse_json(response.content))["format"] == "hephaestus-backup"
        assert int(response.headers["content-length"]) == len(response.content)
        disposition = response.headers["content-disposition"]
        assert disposition.startswith('attachment; filename="hephaestus-backup-')


async def test_an_export_holds_the_newest_turn_while_the_embedding_server_hangs():
    embedding = asyncio.Event()

    class HungEmbedder(Embedder):
        @override
        async def embed(self, owner_id: str, texts: list[str]) -> EmbeddingBatch:
            _ = await embedding.wait()
            raise DegradedCapabilityError("no embedder")

        @override
        async def is_available(self, owner_id: str) -> bool:
            return True

    async with client_app() as (client, app):
        store = app_state(app).conversations
        cid = await store.create_conversation(OPERATOR_ID)
        store.embedder = HungEmbedder()
        for text in ("first", "newest"):
            _ = store.record(cid, [ModelRequest(parts=[UserPromptPart(content=text)])])
        async with asyncio.timeout(10):
            saved = await _exported(client)
        embedding.set()

        payload = parse_json(gzip.decompress(open_file(SECRET, BytesIO(saved)).payload))
        messages = arr(obj(obj(obj(payload)["sections"])["threads"])["Message"])
        assert [obj(message)["text"] for message in messages] == ["first", "newest"]


async def test_an_export_gives_up_on_turns_that_never_get_stored(monkeypatch: pytest.MonkeyPatch):
    async def never(_self: ConversationStore) -> None:
        _ = await asyncio.Event().wait()

    async with client_app() as (client, _):
        with monkeypatch.context() as patched:
            patched.setattr(backup_routes, "WRITE_OUT_TIMEOUT_S", 0.01)
            patched.setattr(ConversationStore, "written", never)
            refused = await client.post("/backup/export", json={"secret": SECRET})
            assert refused.status_code == 503
            assert "still being saved" in s(json_body(refused)["detail"])
            rest = await client.post(
                "/backup/export", json={"secret": SECRET, "include": ["memories"]}
            )
            assert rest.status_code == 200


async def test_an_export_holds_a_memory_file_nothing_has_read_yet():
    async with client_app() as (client, app):
        await _memory(client, "Deploys go out on Thursdays")
        folder = app_state(app).settings.memory_dir
        _ = (folder / "wifi.md").write_text("The password is on the fridge\n")
        saved = await _exported(client)
    async with client_app() as (client, _):
        report = json_body(await send_backup(client, saved))
        assert obj(report["imported"])["memories"] == 2


async def test_the_export_says_when_an_answer_is_still_under_way():
    async with client_app() as (client, app):
        run = Run(
            id="r", kind="chat", owner_id=OPERATOR_ID, stream=RunStream(), conversation_id="c"
        )
        app_state(app).runs.register(run)
        for status, include, said in (
            (RunStatus.running, None, "true"),
            (RunStatus.running, ["memories"], "false"),
            (RunStatus.done, None, "false"),
        ):
            run.status = status
            body = {"secret": SECRET} if include is None else {"secret": SECRET, "include": include}
            response = await client.post("/backup/export", json=body)
            assert response.headers[backup_routes.ANSWERING_HEADER] == said


async def test_the_export_says_whether_this_host_could_restore_it(monkeypatch: pytest.MonkeyPatch):
    async with client_app() as (client, _):
        fits = await client.post("/backup/export", json={"secret": SECRET})
        monkeypatch.setattr(envelope, "MAX_FILE_BYTES", 10)
        too_large = await client.post("/backup/export", json={"secret": SECRET})

        assert fits.headers[backup_routes.OPENS_HERE_HEADER] == "true"
        assert too_large.headers[backup_routes.OPENS_HERE_HEADER] == "false"
        assert int(fits.headers[backup_routes.MEMORY_NEEDED_HEADER]) > len(fits.content)
        # The page is on another origin and reads only what is exposed to it.
        exposed = fits.headers["access-control-expose-headers"]
        for name in (
            backup_routes.OPENS_HERE_HEADER,
            backup_routes.MEMORY_NEEDED_HEADER,
            backup_routes.ANSWERING_HEADER,
        ):
            assert name in exposed
        # Private files weigh in the size, and the manifest is readable while they are locked.
        manifest = json_body(await client.get("/backup/manifest"))
        assert set(manifest) == {"createdAt", "items"}


async def test_a_restored_thread_read_while_it_was_gone_shows_and_grows():
    async with client_app() as (client, app):
        store = app_state(app).conversations
        cid = await store.create_conversation(OPERATOR_ID)
        _ = store.record(cid, [ModelRequest(parts=[UserPromptPart(content="first")])])
        saved = await _exported(client)
        await store.delete_conversation(cid)
        assert await store.history(cid) == []

        assert (await send_backup(client, saved)).status_code == 200

        assert len(await store.history(cid)) == 1
        _ = store.record(cid, [ModelResponse(parts=[TextPart(content="second")])])
        await store.flush()
        store.evict_cache()
        assert len(await store.history(cid)) == 2


async def test_a_turn_sent_in_a_restored_thread_before_the_import_ends_is_kept(
    monkeypatch: pytest.MonkeyPatch,
):
    async with client_app() as (client, app):
        store = app_state(app).conversations
        cid = await store.create_conversation(OPERATOR_ID)
        _ = store.record(cid, [ModelRequest(parts=[UserPromptPart(content="first")])])
        saved = await _exported(client)
        await store.delete_conversation(cid)
        settle = ImportAftercare.settle

        async def answered_first(
            self: ImportAftercare, owner_id: str, report: BackupImportReport
        ) -> None:
            assert len(await store.history(cid)) == 1
            _ = store.record(cid, [ModelResponse(parts=[TextPart(content="during")])])
            await settle(self, owner_id, report)

        monkeypatch.setattr(ImportAftercare, "settle", answered_first)
        assert (await send_backup(client, saved)).status_code == 200

        assert len(await store.history(cid)) == 2
        _ = store.record(cid, [ModelRequest(parts=[UserPromptPart(content="after")])])
        await store.flush()
        store.evict_cache()
        assert len(await store.history(cid)) == 3


async def test_a_restore_embeds_what_it_brought(monkeypatch: pytest.MonkeyPatch):
    async def spec(_self: ModelRegistry, _owner: str) -> EndpointSpec:
        return EndpointSpec(base_url="http://stub.invalid/v1", model="embed-m")

    async def embed(_self: RegistryEmbedder, _owner: str, texts: list[str]) -> EmbeddingBatch:
        return EmbeddingBatch(vectors=[[1.0, 0.0] for _ in texts], model="embed-m", dim=2)

    async with client_app() as (client, app):
        store = app_state(app).conversations
        cid = await store.create_conversation(OPERATOR_ID)
        _ = store.record(cid, [ModelRequest(parts=[UserPromptPart(content="first")])])
        saved = await _exported(client)
    monkeypatch.setattr(ModelRegistry, "resolve_embedding_spec", spec)
    monkeypatch.setattr(RegistryEmbedder, "embed", embed)
    async with client_app() as (client, app):
        assert (await send_backup(client, saved)).status_code == 200
        reindexer = app_state(app).embedding_reindexer
        async with asyncio.timeout(5):
            while reindexer.status().state == "running":
                await asyncio.sleep(0.01)
        with read_session(app_state(app).db_engine) as session:
            assert list(session.exec(select(Message.embedding_model)).all()) == ["embed-m"]


async def test_an_export_cut_off_midway_is_not_the_last_one():
    async with client_app() as (_client, app):
        service = app_state(app).backup
        file, manifest = await service.export(OPERATOR_ID, SECRET)
        sending = backup_routes.sent(service, file, manifest)
        assert await anext(sending) == file.head
        assert await service.last_manifest(OPERATOR_ID) is None

        assert [chunk async for chunk in sending][-1] == file.tail
        assert await service.last_manifest(OPERATOR_ID) == manifest


async def test_contents_reports_the_discovered_groups():
    async with client_app() as (client, _):
        await _memory(client, "Deploys go out on Thursdays")

        contents = json_body(await client.get("/backup/contents"))
        assert {"memories", "skills", "settings", "preferences"} <= set(
            map(s, arr(contents["sections"]))
        )
        assert (
            dict((obj(i)["name"], obj(i)["count"]) for i in arr(contents["items"]))["memories"] == 1
        )
        assert n(contents["maxFileBytes"]) > 0
        assert "the secrets vault" in arr(contents["notIncluded"])


async def test_export_then_reimport_is_idempotent():
    async with client_app() as (client, _):
        await _memory(client, "Deploys go out on Thursdays")
        saved = await _exported(client)
        assert b"Thursdays" not in saved

        first = json_body(await send_backup(client, saved))
        # The rows are already here: a restore onto its own source adds nothing.
        assert obj(first["imported"])["memories"] == 0
        assert obj(first["skipped"])["memories"] == 1
        assert len(json_list(await client.get("/memory"))) == 1


async def test_a_file_the_browser_saved_before_still_imports_and_include_narrows_it():
    async with client_app() as (source, _):
        await _memory(source, "Deploys go out on Thursdays")
        saved = await _exported(source)
    # Older files were parsed and compactly re-serialized by the page.
    older = json.dumps(parse_json(saved), separators=(",", ":")).encode()
    async with client_app() as (client, _):
        report = json_body(await send_backup(client, older, include=["memories"]))
        assert obj(report["imported"]) == {"memories": 1}


async def test_a_wrong_secret_is_400_not_an_auth_failure():
    async with client_app() as (client, _):
        await _memory(client, "A fact")
        # 400, deliberately: 401/423 would have the frontend client drop the session and
        # bounce to login over a mistyped recovery passphrase.
        wrong = await send_backup(client, await _exported(client), secret="nope")
        assert wrong.status_code == 400


async def test_a_file_that_is_not_a_backup_is_422():
    async with client_app() as (client, _):
        for content in (b'{"hello": "world"}', b"", b"\x00" * 200_000):
            assert (await send_backup(client, content)).status_code == 422


async def test_an_import_needs_a_file_and_a_passphrase():
    async with client_app() as (client, _):
        assert (await send_backup(client, b"{}", secret="")).status_code == 422
        assert (await client.post("/backup/import", data={"secret": SECRET})).status_code == 422
        assert (await client.post("/backup/import", json={"secret": SECRET})).status_code == 422


async def test_an_oversized_upload_is_refused_before_it_is_read(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(backup_routes, "MAX_FILE_BYTES", -backup_routes.FORM_MARGIN_BYTES)
    async with client_app() as (client, _):
        refused = await send_backup(client, b"{}")
        assert refused.status_code == 413
        assert "too large" in s(json_body(refused)["detail"])


async def test_export_requires_a_secret():
    async with client_app() as (client, _):
        assert (await client.post("/backup/export", json={"secret": ""})).status_code == 422
