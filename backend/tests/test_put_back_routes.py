"""The turn put-back routes: a preview of what a turn changed by any means, then restoring
it, with a file changed since left alone."""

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
from services.home.checkpoints import SHARED_STORES, Checkpoints, Turn
from services.home.paths import MEMORY
from services.registry import ModelRegistry

from ._helpers import (
    client_app,
    patch_model_resolution,
    register_stub_provider,
    settle,
    stub_resolution,
)
from ._json import arr, json_body, obj, s


async def test_a_turn_is_previewed_then_put_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    patch_model_resolution(monkeypatch)
    root = tmp_path / "project"
    root.mkdir()
    _ = (root / "app.py").write_text("zero\n")
    _ = (root / "notes.md").write_text("mine\n")
    async with client_app() as (client, app):
        project = json_body(
            await client.post("/projects", json={"name": "work", "rootPath": str(root)})
        )
        project_id = s(project["id"])
        conv = await app_state(app).conversations.create_conversation(
            "operator", project_id=project_id
        )
        created = json_body(
            await client.post("/chat", json={"prompt": "go", "conversation_id": conv})
        )
        async with client.stream("GET", f"/runs/{s(created['run_id'])}/events") as resp:
            async for _ in resp.aiter_lines(max_line_length=None):
                pass
        messages = [
            obj(m) for m in arr(json_body(await client.get(f"/conversations/{conv}"))["messages"])
        ]
        user = next(s(m["id"]) for m in messages if m["role"] == "user")
        assistant = next(s(m["id"]) for m in messages if m["role"] == "assistant")

        checkpoints = app_state(app).capabilities.get(Checkpoints)
        await checkpoints.begin("run-x", Turn(conv, user), project_id, root)
        _ = (root / "app.py").write_text("by a command\n")
        _ = (root / "made.py").write_text("new\n")
        _ = (root / "notes.md").write_text("by the turn\n")
        await checkpoints.finish("run-x")
        _ = (root / "notes.md").write_text("by hand since\n")

        url = f"/conversations/{conv}/turns/put-back"
        preview = json_body(await client.get(f"{url}?messageId={assistant}"))
        [changed] = [obj(p) for p in arr(preview["projects"])]
        assert changed["projectId"] == project_id
        assert sorted((s(obj(f)["path"]), s(obj(f)["status"])) for f in arr(changed["files"])) == [
            ("app.py", "modified"),
            ("made.py", "added"),
            ("notes.md", "modified"),
        ]
        assert (root / "app.py").read_text() == "by a command\n"

        done = json_body(await client.post(url, json={"messageId": assistant}))
        assert done["reverted"] == 2
        assert [obj(k)["path"] for k in arr(done["skipped"])] == ["notes.md"]
        assert (root / "app.py").read_text() == "zero\n"
        assert not (root / "made.py").exists()
        assert (root / "notes.md").read_text() == "by hand since\n"


async def _prompt_id(client: AsyncClient, conv: str) -> str:
    created = json_body(await client.post("/chat", json={"prompt": "go", "conversation_id": conv}))
    async with client.stream("GET", f"/runs/{s(created['run_id'])}/events") as resp:
        async for _ in resp.aiter_lines(max_line_length=None):
            pass
    messages = [
        obj(m) for m in arr(json_body(await client.get(f"/conversations/{conv}"))["messages"])
    ]
    return next(s(m["id"]) for m in messages if m["role"] == "user")


async def test_a_turns_memory_edit_is_previewed_and_put_back(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with client_app() as (client, app):
        conv = await app_state(app).conversations.create_conversation("operator")
        user = await _prompt_id(client, conv)
        memory = app_state(app).memory.folder.ensure()
        _ = (memory / "tea.md").write_text("green\n")

        checkpoints = app_state(app).capabilities.get(Checkpoints)
        await checkpoints.begin("run-x", Turn(conv, user), SHARED_STORES[MEMORY], memory)
        _ = (memory / "tea.md").write_text("black\n")
        await checkpoints.finish("run-x")

        url = f"/conversations/{conv}/turns/put-back"
        preview = json_body(await client.get(f"{url}?messageId={user}"))
        [changed] = [obj(p) for p in arr(preview["projects"])]
        assert changed["name"] == "Memory"
        done = json_body(await client.post(url, json={"messageId": user}))
        assert done["reverted"] == 1
        assert (memory / "tea.md").read_text() == "green\n"


def _turn_writes(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, project_id: str, target: Path
) -> None:
    """The turn's model snapshots the project as a file tool does, then changes ``target``."""
    state = app_state(app)

    async def respond(_messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        [run] = [r for r in state.runs.list() if not r.is_terminal]
        if run.conversation_id is not None and run.kind == "chat":
            turn = Turn(run.conversation_id, run.prompt_message_id)
            await state.capabilities.get(Checkpoints).begin(run.id, turn, project_id, target.parent)
            _ = target.write_text("def below_threshold():\n")
        yield "renamed"

    async def resolve_detailed(self: ModelRegistry, _role: str, **_kwargs: object):
        return await stub_resolution(self, FunctionModel(stream_function=respond))

    register_stub_provider(monkeypatch)
    monkeypatch.setattr(ModelRegistry, "resolve_detailed", resolve_detailed)


async def test_a_put_back_right_after_the_turn_ends_restores_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    root = tmp_path / "project"
    root.mkdir()
    target = root / "inventory.py"
    _ = target.write_text("def low_stock():\n")
    async with client_app() as (client, app):
        project_id = s(
            json_body(await client.post("/projects", json={"name": "inv", "rootPath": str(root)}))[
                "id"
            ]
        )
        _turn_writes(monkeypatch, app, project_id, target)
        checkpoints = app_state(app).capabilities.get(Checkpoints)
        # Holds the terminal hook's `after` snapshot back, as a slow one over many stores does.
        gate = asyncio.Event()
        finish = checkpoints.finish

        async def held(run_id: str) -> None:
            _ = await gate.wait()
            await finish(run_id)

        monkeypatch.setattr(checkpoints, "finish", held)
        conv = await app_state(app).conversations.create_conversation(
            "operator", project_id=project_id
        )
        user = await _prompt_id(client, conv)

        url = f"/conversations/{conv}/turns/put-back"
        preview = json_body(await client.get(f"{url}?messageId={user}"))
        assert [obj(p)["projectId"] for p in arr(preview["projects"])] == [project_id]
        done = json_body(await client.post(url, json={"messageId": user}))
        assert (done["reverted"], done["skipped"]) == (1, [])
        assert target.read_text() == "def low_stock():\n"

        gate.set()
        await settle(app)
        # The held hook found the turn already complete and left its snapshot alone.
        again = json_body(await client.get(f"{url}?messageId={user}"))
        assert again["projects"] == preview["projects"]


async def test_a_project_without_a_complete_snapshot_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    patch_model_resolution(monkeypatch)
    root = tmp_path / "project"
    root.mkdir()
    _ = (root / "app.py").write_text("zero\n")
    async with client_app() as (client, app):
        project_id = s(
            json_body(await client.post("/projects", json={"name": "work", "rootPath": str(root)}))[
                "id"
            ]
        )
        conv = await app_state(app).conversations.create_conversation(
            "operator", project_id=project_id
        )
        user = await _prompt_id(client, conv)
        checkpoints = app_state(app).capabilities.get(Checkpoints)
        await checkpoints.begin("run-still-going", Turn(conv, user), project_id, root)
        _ = (root / "app.py").write_text("by the turn\n")

        url = f"/conversations/{conv}/turns/put-back"
        done = json_body(await client.post(url, json={"messageId": user}))
        assert done["reverted"] == 0
        assert [obj(k) for k in arr(done["skipped"])] == [
            {"projectId": project_id, "path": "*", "reason": "this turn is still running"}
        ]
        assert (root / "app.py").read_text() == "by the turn\n"


async def test_an_unknown_message_is_not_found(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with client_app() as (client, app):
        conv = await app_state(app).conversations.create_conversation("operator")
        missing = await client.get(f"/conversations/{conv}/turns/put-back?messageId=nope")
        assert missing.status_code == 404
