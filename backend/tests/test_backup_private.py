"""Exporting what the Private area guards takes the PIN, restoring takes one that is set, and
nothing says what it guards."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from core.exceptions import PrivateAreaLocked
from models.app_setting import AppSetting
from routes.deps import app_state
from services.backup import BackupEntity
from services.backup.reader import OwnedRows

from ._helpers import client_app
from ._json import json_body, obj
from .test_backup_routes import send_backup
from .test_backup_threads import (
    OWNER,
    SECRET,
    Host,
    branched_thread,
    host,
    payload_of,
    sealed,
    table,
    turn,
)
from .test_backup_uploads import stored_file

PIN = {"pin": "4821"}


async def _export(
    client: httpx2.AsyncClient, include: list[str] | None = None
) -> tuple[int, bytes]:
    body = {"secret": SECRET} if include is None else {"secret": SECRET, "include": include}
    response = await client.post("/backup/export", json=body)
    return response.status_code, response.content


async def _locked_with_pin(client: httpx2.AsyncClient) -> None:
    assert (await client.post("/private/pin", json=PIN)).status_code == 200
    assert (await client.post("/private/lock")).status_code == 200


async def _private_rows(app: FastAPI) -> None:
    state = app_state(app)
    cid = await state.conversations.create_conversation(OWNER, private=True)
    _ = state.conversations.record(cid, turn("hidden", "yes"))
    await state.conversations.flush()
    _ = await state.uploads.create(OWNER, "pay.txt", "text/plain", b"98000", private=True)


@pytest.mark.parametrize("include", [["threads"], ["uploads"], ["memories", "threads"], None])
async def test_a_locked_area_refuses_its_groups_the_same_whether_or_not_it_holds_any(
    include: list[str] | None,
):
    async with client_app() as (client, app):
        await _locked_with_pin(client)
        empty = await _export(client, include)
        await _private_rows(app)
        holding = await _export(client, include)

        assert empty[0] == 403
        assert b"private_locked" in empty[1]
        assert holding == empty
        assert (await client.get("/backup/manifest")).content == b"null"


async def test_a_locked_area_lets_every_other_group_out():
    async with client_app() as (client, app):
        await _locked_with_pin(client)
        await _private_rows(app)
        others = [n for n in app_state(app).backup.sections() if n not in ("threads", "uploads")]
        assert (await _export(client, others))[0] == 200
        assert (await _export(client, []))[0] == 200


async def test_the_pin_opens_the_export_with_the_private_rows_in_it(tmp_path: Path):
    async with client_app() as (client, app):
        await _locked_with_pin(client)
        await _private_rows(app)
        assert (await client.post("/private/unlock", json=PIN)).status_code == 200
        status, saved = await _export(client)
        assert status == 200
    async with host(tmp_path, "target") as target:
        _ = await target.restore(saved)
        assert len(await target.store.private_ids(OWNER)) == 1


async def test_a_refused_export_reads_no_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    async with host(tmp_path, "source") as source:
        _ = await source.store.create_conversation(OWNER, private=True)
        read: list[str] = []

        def stream(_self: object, *_: object):
            read.append("row")
            return iter(())

        monkeypatch.setattr(OwnedRows, "stream", stream)
        with pytest.raises(PrivateAreaLocked):
            _ = await source.backup.export(OWNER, SECRET)
        assert read == []


async def test_relocking_midway_leaves_a_whole_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """The area is asked about once, before the first row."""
    async with client_app() as (client, app):
        assert (await client.post("/private/pin", json=PIN)).status_code == 200
        await _private_rows(app)
        area = app_state(app).private_area
        original = OwnedRows.stream

        def lock_then_stream(
            self: OwnedRows, entity: BackupEntity, columns: tuple[str, ...]
        ) -> Iterator[dict[str, object]]:
            area.lock()
            return original(self, entity, columns)

        monkeypatch.setattr(OwnedRows, "stream", lock_then_stream)
        status, saved = await _export(client)
        assert status == 200
        assert not area.is_unlocked()
    monkeypatch.undo()
    async with host(tmp_path, "target") as target:
        _ = await target.restore(saved)
        [hidden] = await target.store.private_ids(OWNER)
        assert len(target.messages(hidden)) == 2


# --- a workspace with no PIN ----------------------------------------------------------------


async def test_without_a_pin_or_a_restore_there_is_nothing_to_guard():
    async with client_app() as (client, app):
        _ = await app_state(app).conversations.create_conversation(OWNER)
        assert (await _export(client))[0] == 200


async def _backup_of(tmp_path: Path, *, private: bool) -> bytes:
    async with host(tmp_path, f"source-{private}") as source:
        cid = await source.store.create_conversation(OWNER, private=private)
        _ = source.store.record(cid, turn("q", "a"))
        return await source.export()


async def test_after_a_restore_a_pin_is_asked_for_whatever_the_file_held(tmp_path: Path):
    answers: list[tuple[int, bytes]] = []
    for private in (False, True):
        saved = await _backup_of(tmp_path, private=private)
        async with client_app() as (client, _):
            assert (await send_backup(client, saved)).status_code == 200
            answers.append(await _export(client))
            assert (await _export(client, ["memories"]))[0] == 200
            # Choosing a first PIN opens the area.
            assert (await client.post("/private/pin", json=PIN)).status_code == 200
            assert (await _export(client))[0] == 200
    assert answers[0] == answers[1]
    assert answers[0][0] == 403


async def test_a_private_row_that_came_some_other_way_is_not_exported_unguarded(tmp_path: Path):
    async with host(tmp_path, "source") as source:
        _ = await source.store.create_conversation(OWNER, private=True)
        assert source.rows(AppSetting) == []
        with pytest.raises(PrivateAreaLocked):
            _ = await source.backup.export(OWNER, SECRET, include=["threads"])


# --- what a restore says --------------------------------------------------------------------


async def test_a_restore_never_counts_private_rows(tmp_path: Path):
    ordinary = await _backup_of(tmp_path, private=False)
    hidden = await _backup_of(tmp_path, private=True)
    async with client_app() as (client, _):
        report = json_body(await send_backup(client, hidden))
        for outcome in ("imported", "skipped", "failed"):
            assert obj(report[outcome])["threads"] == 0
        assert report["privateFailed"] is False
        again = json_body(await send_backup(client, hidden))
        assert obj(again["skipped"])["threads"] == 0
        assert obj(json_body(await send_backup(client, ordinary))["imported"])["threads"] == 1


async def test_a_locked_area_refuses_a_restore_before_the_file_is_opened(tmp_path: Path):
    """Whatever is sent, a wrong passphrase or no file at all: the answer describes nothing."""
    saved = await _backup_of(tmp_path, private=False)
    async with client_app() as (client, app):
        await _locked_with_pin(client)
        answers = [
            await send_backup(client, saved),
            await send_backup(client, saved, secret="wrong"),
            await send_backup(client, b"not a backup"),
            await client.post("/backup/import", data={"secret": SECRET}),
        ]
        assert {(r.status_code, r.content) for r in answers} == {
            (403, b'{"detail":"private_locked"}')
        }
        assert await app_state(app).conversations.list_conversations(OWNER) == []

        assert (await client.post("/private/unlock", json=PIN)).status_code == 200
        assert (await send_backup(client, saved)).status_code == 200
        assert len(await app_state(app).conversations.list_conversations(OWNER)) == 1


async def test_private_items_that_fail_are_said_without_a_number(tmp_path: Path):
    async with host(tmp_path, "source") as source:
        source.add(stored_file(source, private=True))
        _ = await branched_thread(source.store)
        hidden = await branched_thread(source.store, private=True)
        payload = payload_of(await source.export())
    broken = payload_of(sealed(payload))
    for message in table(broken, "threads", "Message"):
        if message["conversation_id"] == hidden and message["seq"] == 1:
            message["parent_id"] = "0" * 32
    [upload] = table(payload, "uploads", "Upload")
    upload["blob_enc"] = {"not": "bytes"}
    for damaged in (broken, payload):
        async with client_app() as (client, _):
            report = json_body(await send_backup(client, sealed(damaged)))
            assert report["privateFailed"] is True
            assert obj(report["imported"])["threads"] == 1
            assert set(obj(report["failed"]).values()) == {0}


async def test_a_thread_made_private_here_is_not_reported_as_already_here(tmp_path: Path):
    """The file has it as an ordinary thread, so "already here" would say it is hidden here."""

    async def made_private(target: Host, saved: bytes) -> None:
        _ = await target.restore(saved)
        for row in await target.store.list_conversations(OWNER):
            _ = await target.store.set_private(row.id, True)

    saved = await _backup_of(tmp_path, private=False)
    async with host(tmp_path, "target") as target:
        await made_private(target, saved)
        report = await target.restore(saved)
        assert report.imported["threads"] == 0
        assert report.skipped["threads"] == 0
