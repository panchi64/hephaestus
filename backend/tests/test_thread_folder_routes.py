"""Adding, changing and removing a thread's folders over HTTP, at rest and during a run."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx2 import AsyncClient
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

from routes.deps import app_state
from services.home.thread_folders import BASE_SHARES, FOLDER_NOTICE, ThreadFolders
from services.registry import ModelRegistry
from services.vm.mounts import MAX_SHARES_ONLINE

from ._helpers import (
    client_app,
    patch_model_resolution,
    register_stub_provider,
    settle,
    stub_resolution,
)
from ._json import arr, json_body, obj, s

OWNER = "operator"


async def _thread(app: FastAPI) -> str:
    return await app_state(app).conversations.create_conversation(OWNER)


def _url(thread: str) -> str:
    return f"/operator/conversations/{thread}/folders"


def _folder(tmp_path: Path, name: str = "photos") -> Path:
    folder = tmp_path / name
    folder.mkdir()
    return folder


async def _add(client: AsyncClient, thread: str, folder: Path) -> str:
    added = await client.post(_url(thread), json={"path": str(folder)})
    assert added.status_code == 200, added.text
    return s(obj(arr(json_body(added)["folders"])[-1])["projectId"])


def _hold_the_model(monkeypatch: pytest.MonkeyPatch) -> tuple[asyncio.Event, asyncio.Event]:
    """A model that says it has started and answers when let go."""
    started, go = asyncio.Event(), asyncio.Event()

    async def stream(_messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        started.set()
        _ = await go.wait()
        yield "done"

    register_stub_provider(monkeypatch)

    async def resolve_detailed(self: ModelRegistry, _role: str, **_kwargs: object):
        return await stub_resolution(self, FunctionModel(stream_function=stream))

    monkeypatch.setattr(ModelRegistry, "resolve_detailed", resolve_detailed)
    return started, go


async def test_a_folder_is_checked_added_lowered_and_removed(tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    async with client_app() as (client, app):
        thread = await _thread(app)
        checked = json_body(
            await client.post("/operator/folders/check", json={"path": f"{folder}/"})
        )
        assert checked == {"path": str(folder.resolve()), "name": "photos", "covered": False}
        project_id = await _add(client, thread, folder)
        again = json_body(await client.post(_url(thread), json={"path": str(folder)}))
        assert again["changed"] is False
        projects = arr(json_body(await client.get("/projects"))["projects"])
        assert projects == []

        lowered = json_body(
            await client.patch(f"{_url(thread)}/{project_id}", json={"writable": False})
        )
        assert obj(arr(lowered["folders"])[0])["writable"] is False
        gone = json_body(await client.delete(f"{_url(thread)}/{project_id}"))
        assert gone["folders"] == []
        assert (await client.delete(f"{_url(thread)}/{project_id}")).status_code == 404


async def test_a_refused_folder_says_why_and_creates_no_thread(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    patch_model_resolution(monkeypatch)
    ok = _folder(tmp_path)
    async with client_app() as (client, app):
        thread = await _thread(app)
        for path in ("/etc", str(tmp_path / "missing"), "relative"):
            refused = await client.post(_url(thread), json={"path": path})
            assert refused.status_code == 422, path
        before = len(await app_state(app).conversations.list_conversations(OWNER))
        folders = [{"path": str(ok)}, {"path": "/etc"}]
        sent = await client.post("/chat", json={"prompt": "go", "folders": folders})
        assert sent.status_code == 422
        assert len(await app_state(app).conversations.list_conversations(OWNER)) == before


async def test_a_folder_is_checked_against_those_already_chosen(tmp_path: Path) -> None:
    outer = _folder(tmp_path)
    inner = _folder(outer, "2024")
    async with client_app() as (client, _app):

        async def check(path: Path, *beside: Path) -> tuple[int, object]:
            body = {"path": str(path), "beside": [{"path": str(b)} for b in beside]}
            answer = await client.post("/operator/folders/check", json=body)
            return answer.status_code, json_body(answer).get("covered")

        assert await check(outer) == (200, False)
        assert await check(outer, outer) == (200, True)
        assert await check(inner, outer) == (200, True)
        assert (await check(outer, inner))[0] == 422
        others = [_folder(tmp_path, f"f{i}") for i in range(MAX_SHARES_ONLINE - BASE_SHARES)]
        assert (await check(outer, *others))[0] == 422


async def test_a_new_thread_starts_with_its_folders(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    patch_model_resolution(monkeypatch)
    one, two = _folder(tmp_path, "one"), _folder(tmp_path, "two")
    async with client_app() as (client, app):
        folders = [{"path": str(one)}, {"path": str(two), "writable": False}]
        created = json_body(await client.post("/chat", json={"prompt": "go", "folders": folders}))
        thread = s(created["conversation_id"])
        await settle(app)
        listed = json_body(await client.get(_url(thread)))
        assert [(obj(f)["name"], obj(f)["writable"]) for f in arr(listed["folders"])] == [
            ("one", True),
            ("two", False),
        ]


async def test_an_api_token_adds_no_folder(tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    async with client_app(auth_enabled=True, passphrase=None) as (client, app):
        _ = await client.post("/setup", json={"password": "the-password"})
        thread = await _thread(app)
        issued = await client.post("/tokens", json={"label": "cli", "scopes": ["chat"]})
        headers = {"Authorization": f"Bearer {s(json_body(issued)['token'])}"}
        client.cookies.clear()
        body = {"path": str(folder)}
        for refused in (
            await client.post(_url(thread), json=body, headers=headers),
            await client.get(_url(thread), headers=headers),
            await client.post("/operator/folders/check", json=body, headers=headers),
            await client.patch(f"{_url(thread)}/p", json={"writable": True}, headers=headers),
            await client.delete(f"{_url(thread)}/p", headers=headers),
            await client.post("/chat", json={"prompt": "go", "folders": [body]}, headers=headers),
        ):
            assert refused.status_code == 403


async def test_a_thread_takes_as_many_folders_as_its_machine_can_mount(tmp_path: Path) -> None:
    async with client_app() as (client, app):
        thread = await _thread(app)
        room = MAX_SHARES_ONLINE - BASE_SHARES
        for i in range(room):
            _ = await _add(client, thread, _folder(tmp_path, f"f{i}"))
        full = await client.post(_url(thread), json={"path": str(_folder(tmp_path, "more"))})
        assert full.status_code == 422 and "as many folders" in full.text


async def test_a_running_turn_is_told_and_stopped_only_on_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started, _ = _hold_the_model(monkeypatch)
    folder = _folder(tmp_path)
    async with client_app() as (client, app):
        thread = await _thread(app)
        created = await client.post("/chat", json={"prompt": "go", "conversation_id": thread})
        assert created.status_code == 202, created.text
        async with asyncio.timeout(5):
            _ = await started.wait()
        project_id = await _add(client, thread, folder)
        inbox = app_state(app).runs.inbox(thread, OWNER)
        [notice] = inbox.messages
        assert notice.notice == FOLDER_NOTICE and "~/" not in notice.text

        busy = await client.delete(f"{_url(thread)}/{project_id}")
        assert busy.status_code == 409
        stopped = await client.delete(f"{_url(thread)}/{project_id}?stop=true")
        assert stopped.status_code == 200, stopped.text
        assert json_body(stopped)["folders"] == []
        assert app_state(app).runs.active_run_for(thread, OWNER) is None
        await settle(app)


async def test_a_notice_the_turn_never_took_starts_no_turn(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started, go = _hold_the_model(monkeypatch)
    async with client_app() as (client, app):
        thread = await _thread(app)
        _ = await client.post("/chat", json={"prompt": "go", "conversation_id": thread})
        async with asyncio.timeout(5):
            _ = await started.wait()
        _ = await _add(client, thread, _folder(tmp_path))
        go.set()
        await settle(app)
        assert app_state(app).runs.inbox(thread, OWNER).messages == ()


async def test_deleting_the_thread_forgets_its_folder(tmp_path: Path) -> None:
    async with client_app() as (client, app):
        thread = await _thread(app)
        _ = await _add(client, thread, _folder(tmp_path))
        assert (await client.delete(f"/conversations/{thread}")).status_code in (200, 204)
        folders = app_state(app).capabilities.get(ThreadFolders)
        assert await folders.access(OWNER, thread) == {}
        assert await app_state(app).projects.list(OWNER, include_one_off=True) == []
