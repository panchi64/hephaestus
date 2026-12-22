"""The backup REST surface (`BACKUP-1..2`): export, re-import, and what it reports."""

from __future__ import annotations

import json

import httpx2
import pytest

from routes import backup as backup_routes
from routes.deps import OPERATOR_ID, app_state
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
