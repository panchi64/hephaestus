"""The turn put-back routes: a preview of what a turn changed by any means, then restoring
it, with a file changed since left alone."""

from __future__ import annotations

from pathlib import Path

import pytest

from routes.deps import app_state
from services.home.checkpoints import Checkpoints, Turn

from ._helpers import client_app, patch_model_resolution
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
            async for _ in resp.aiter_lines():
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


async def test_an_unknown_message_is_not_found(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with client_app() as (client, app):
        conv = await app_state(app).conversations.create_conversation("operator")
        missing = await client.get(f"/conversations/{conv}/turns/put-back?messageId=nope")
        assert missing.status_code == 404
