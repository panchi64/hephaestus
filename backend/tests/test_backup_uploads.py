"""Uploads in a backup: the files, the threads that attach them, and what is rebuilt here."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import cast

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import JsonValue
from pydantic_ai import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.messages import OperatorSource

from core.parts import ATTACHMENTS_TOPIC, Attached
from models.upload import Upload, UploadStatus
from routes.deps import app_state
from services.backup import ImportAftercare, envelope
from services.backup.merge import FileTable, Merger
from services.conversations import ConversationStore
from services.uploads import UploadStore

from ._helpers import client_app
from ._json import arr, json_body, n, obj, s
from .test_backup_routes import send_backup
from .test_backup_threads import OWNER, SECRET, Host, branched_thread, host, turn

NOTES = b"the zebrafinch report"


def stored_file(
    source: Host, content: bytes = NOTES, *, private: bool = False, **more: object
) -> Upload:
    upload = Upload(
        owner_id=OWNER,
        filename_enc=source.vault.encrypt_str("notes.txt"),
        mime="text/plain",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        blob_enc=source.vault.encrypt_bytes(content),
        private=private,
    )
    for name, value in more.items():
        setattr(upload, name, value)
    return upload


async def thread_with(store: ConversationStore, upload_id: str, *, private: bool = False) -> str:
    """A thread whose stored prompt lists the file to the model by id, as a real one does."""
    listing = Attached(
        content=f"- notes.txt (id: {upload_id}, text/plain, 21 bytes)",
        topic=ATTACHMENTS_TOPIC,
        source=OperatorSource(),
    )
    messages: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart(content="read it"), listing]),
        ModelResponse(parts=[TextPart(content="read")], model_name="m"),
    ]
    cid = await store.create_conversation(OWNER, private=private)
    _ = store.record(cid, messages, attachment_ids=[upload_id])
    await store.flush()
    return cid


async def test_files_round_trip_and_are_sealed_again(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        upload = stored_file(source)
        upload_id = upload.id
        source.add(upload)
        cid = await thread_with(source.store, upload_id)

        report = await target.restore(await source.export())

        assert report.imported["uploads"] == 1
        [row] = target.rows(Upload)
        assert row.id == upload_id
        assert target.vault.decrypt_bytes(row.blob_enc) == NOTES
        assert target.vault.decrypt_str(row.filename_enc) == "notes.txt"
        assert target.messages(cid)[0]["attachment_ids"] == [upload_id]


async def test_a_backup_that_packs_very_small_is_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(envelope, "_RATIO_FLOOR_BYTES", 1)
    # Low enough for any zlib: zlib-ng's fast level packs zeros to about 1:100, not 1:1000.
    monkeypatch.setattr(envelope, "_MAX_RATIO", 10)
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        source.add(stored_file(source, b"\0" * 2_000_000))
        file, _ = await source.backup.export(OWNER, SECRET)
        assert file.unpacked > file.size * 10
        assert file.opens_here
        report = await target.restore(b"".join(file.chunks()))
        assert report.imported["uploads"] == 1


async def test_an_attachment_already_here_is_pointed_at_the_local_copy(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        theirs, ours = stored_file(source), stored_file(target)
        their_id, our_id = theirs.id, ours.id
        source.add(theirs)
        target.add(ours)
        cid = await thread_with(source.store, their_id)

        report = await target.restore(await source.export())

        assert report.skipped["uploads"] == 1
        assert [row.id for row in target.rows(Upload)] == [our_id]
        prompt = target.messages(cid)[0]
        assert prompt["attachment_ids"] == [our_id]
        # The id the model was shown opens the file too.
        assert f"(id: {our_id}," in str(prompt["blob"])
        assert their_id not in str(prompt["blob"])


async def test_leaving_uploads_out_keeps_the_threads_reference(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        upload = stored_file(source)
        upload_id = upload.id
        source.add(upload)
        cid = await thread_with(source.store, upload_id)
        everything_else = [name for name in source.backup.sections() if name != "uploads"]

        report = await target.restore(await source.export(everything_else))

        assert report.imported["threads"] == 1
        assert target.rows(Upload) == []
        # Kept, so the page can say so, and a later import of the files fills it in.
        assert target.messages(cid)[0]["attachment_ids"] == [upload_id]
        _ = await target.restore(await source.export())
        assert [row.id for row in target.rows(Upload)] == [upload_id]


async def test_the_size_covers_only_files_that_are_not_private(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        source.add(stored_file(source), stored_file(source, b"secret" * 100, private=True))

        counts = {item.name: item for item in await source.backup.counts(OWNER)}
        file, manifest = await source.backup.export(OWNER, SECRET, private_open=True)

        assert (counts["uploads"].count, counts["uploads"].size) == (1, len(NOTES))
        assert {i.name: i for i in manifest.items}["uploads"] == counts["uploads"]
        assert counts["threads"].size is None
        _ = await target.restore(b"".join(file.chunks()))
        assert sorted(row.private for row in target.rows(Upload)) == [False, True]


async def test_an_extraction_that_was_running_starts_over(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        source.add(stored_file(source, status=UploadStatus.EXTRACTING))
        _ = await target.restore(await source.export())
        assert [row.status for row in target.rows(Upload)] == [UploadStatus.QUEUED]


@asynccontextmanager
async def _restored(
    tmp_path: Path, *, private: bool = False, status: UploadStatus = UploadStatus.DONE
) -> AsyncGenerator[tuple[httpx2.AsyncClient, FastAPI, str, str]]:
    """The app after importing one thread and the file it attaches, over HTTP."""
    async with host(tmp_path, "source") as source:
        upload = stored_file(source, private=private, status=status)
        if status is UploadStatus.DONE:
            upload.has_text = True
            upload.extracted_text_enc = source.vault.encrypt_str(NOTES.decode())
        upload_id = upload.id
        source.add(upload)
        cid = await thread_with(source.store, upload_id, private=private)
        envelope = await source.export()
    async with client_app() as (client, app):
        response = await send_backup(client, envelope)
        assert response.status_code == 200, response.text
        yield client, app, cid, upload_id


async def chunks_of(app: FastAPI, upload_id: str) -> int:
    state = app_state(app)
    await state.uploads.flush()
    await state.corpus_uploads.flush()
    return await state.corpus_chunk_store.count(OWNER, upload_id)


async def test_an_import_puts_files_back_in_search_and_vectors_back_in_line(tmp_path: Path):
    async with _restored(tmp_path) as (_client, app, _cid, upload_id):
        assert await chunks_of(app, upload_id) > 0
        assert app_state(app).embedding_reindexer.status().state != "idle"


async def test_an_import_finishes_the_extraction_the_other_host_had_queued(tmp_path: Path):
    async with _restored(tmp_path, status=UploadStatus.QUEUED) as (_client, app, _cid, upload_id):
        uploads: UploadStore = app_state(app).uploads
        await uploads.flush()
        assert (await uploads.get(OWNER, upload_id)).status == UploadStatus.DONE


async def test_a_private_file_and_thread_come_back_behind_the_pin(tmp_path: Path):
    async with _restored(tmp_path, private=True) as (client, app, cid, upload_id):
        assert arr(cast("JsonValue", (await client.get("/uploads")).json())) == []
        assert (await client.get(f"/conversations/{cid}")).status_code == 403
        assert (await client.post("/private/pin", json={"pin": "4821"})).status_code == 200
        [row] = arr(cast("JsonValue", (await client.get("/uploads")).json()))
        assert s(obj(row)["id"]) == upload_id
        assert (await client.get(f"/conversations/{cid}")).status_code == 200
        assert await app_state(app).conversations.private_ids(OWNER) == {cid}


async def test_a_private_thread_is_announced_so_its_session_folder_is_kept_apart(tmp_path: Path):
    async with _restored(tmp_path, private=True) as (_client, app, cid, _upload_id):
        assert cid in app_state(app).scratch.private_keys()


async def _backup_with_file(tmp_path: Path, *, private: bool) -> bytes:
    async with host(tmp_path, "source") as source:
        upload = stored_file(source, private=private)
        source.add(upload)
        _ = await thread_with(source.store, upload.id, private=private)
        return await source.export()


async def test_a_file_that_is_private_here_stays_so_for_good(tmp_path: Path):
    saved = await _backup_with_file(tmp_path, private=False)
    async with client_app() as (client, app):
        state = app_state(app)
        ours, _ = await state.uploads.create(OWNER, "notes.txt", "text/plain", NOTES, private=True)
        hidden = await thread_with(state.conversations, ours.id, private=True)

        report = json_body(await send_backup(client, saved))

        assert report["releasedPrivate"] is True
        assert (await state.uploads.get(OWNER, ours.id)).private
        # Every later turn and delete recounts who uses the file.
        await state.upload_privacy.reconcile_conversations(OWNER, [hidden])
        assert (await state.uploads.get(OWNER, ours.id)).private


async def test_a_library_file_a_restored_private_thread_uses_moves_and_is_reported(
    tmp_path: Path,
):
    saved = await _backup_with_file(tmp_path, private=True)
    async with client_app() as (client, app):
        ours, _ = await app_state(app).uploads.create(OWNER, "notes.txt", "text/plain", NOTES)

        report = json_body(await send_backup(client, saved))

        assert (await app_state(app).uploads.get(OWNER, ours.id)).private
        assert report["movedToPrivate"] == 1
        assert report["releasedPrivate"] is False


@pytest.mark.parametrize("killed", [False, True])
async def test_a_file_from_an_import_cut_short_is_still_found_by_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, killed: bool
):
    """``killed`` ends the process before the aftercare, so only the next start can repair it."""
    async with host(tmp_path, "source") as source:
        upload = stored_file(source, status=UploadStatus.DONE, has_text=True)
        upload.extracted_text_enc = source.vault.encrypt_str(NOTES.decode())
        upload_id = upload.id
        source.add(upload)
        _ = await branched_thread(source.store)
        saved = await source.export()
    merge = Merger.merge

    async def dies(self: Merger, table: FileTable, parts: Sequence[FileTable]) -> None:
        if table.entity.name == "Conversation":
            raise RuntimeError("stopped midway")
        await merge(self, table, parts)

    async def nothing(*_: object) -> None:
        return None

    home = tmp_path / "home"
    home.mkdir()
    async with client_app(home=home) as (client, app):
        with monkeypatch.context() as patched:
            patched.setattr(Merger, "merge", dies)
            if killed:
                patched.setattr(ImportAftercare, "settle", nothing)
            with pytest.raises(RuntimeError, match="stopped midway"):
                _ = await send_backup(client, saved)
        retried = json_body(await send_backup(client, saved))
        assert obj(retried["skipped"])["uploads"] == 1
        assert (await chunks_of(app, upload_id) > 0) is not killed
    async with client_app(home=home) as (_client, app):
        assert await chunks_of(app, upload_id) > 0


async def test_a_file_of_only_blank_text_is_not_taken_for_one_the_index_missed(tmp_path: Path):
    """The flag is what every start looks for the missed ones by."""
    async with host(tmp_path, "source") as source:
        upload = stored_file(source, b" \n ", status=UploadStatus.DONE, has_text=True)
        upload.extracted_text_enc = source.vault.encrypt_str(" \n ")
        upload_id = upload.id
        source.add(upload)
        saved = await source.export()
    async with client_app() as (client, app):
        assert (await send_backup(client, saved)).status_code == 200
        assert await chunks_of(app, upload_id) == 0
        [listed] = arr(cast("JsonValue", (await client.get("/uploads")).json()))
        assert obj(listed)["hasText"] is False


async def test_the_contents_never_say_whether_private_threads_exist():
    async with client_app() as (client, app):
        store = app_state(app).conversations
        before = json_body(await client.get("/backup/contents"))
        cid = await store.create_conversation(OWNER, private=True)
        _ = store.record(cid, turn("hidden", "yes"))
        await store.flush()
        assert json_body(await client.get("/backup/contents")) == before

        _ = await store.create_conversation(OWNER)
        items = {
            s(obj(i)["name"]): obj(i)
            for i in arr(json_body(await client.get("/backup/contents"))["items"])
        }
        assert n(items["threads"]["count"]) == 1
        assert n(items["uploads"]["size"]) == 0
