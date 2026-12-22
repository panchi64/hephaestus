"""An ordinary file sent in a private thread becomes private however the turn ends."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import NoReturn

import pytest
from pydantic_ai.messages import ModelRequest, UserPromptPart

from routes.deps import OPERATOR_ID
from runs import Run
from services.corpus import CorpusIndex
from services.private_uploads import UploadPrivacy

from ._helpers import client_app, collect_sse_events, patch_model_resolution
from ._json import b, json_body, json_list, obj, s
from .test_private_lock import Area, locked_app

SECRET = b"salary statement zebrafinch 98000"


async def _upload(env: Area) -> str:
    sent = await env.client.post("/uploads", files={"file": ("pay.txt", SECRET, "text/plain")})
    await env.state.uploads.flush()
    await env.state.corpus_uploads.flush()
    return s(json_body(sent)["id"])


async def _found(env: Area) -> list[str]:
    index = env.state.services.get(CorpusIndex)
    return [hit.source_id for hit in await index.retrieve(OPERATOR_ID, "zebrafinch", limit=5)]


async def _reached(env: Area, upload: str) -> tuple[int, bool, bool]:
    """How the file answers now: by id, in the list, in search."""
    listed = [s(obj(row)["id"]) for row in json_list(await env.client.get("/uploads"))]
    by_id = await env.client.get(f"/uploads/{upload}")
    return by_id.status_code, upload in listed, upload in await _found(env)


async def _send(env: Area, upload: str) -> str:
    sent = await env.client.post(
        "/chat",
        json={"prompt": "look", "attachment_ids": [upload], "conversation_id": env.hidden},
    )
    assert sent.status_code == 202, sent.text
    return s(json_body(sent)["run_id"])


async def _lock(env: Area) -> None:
    assert not b(json_body(await env.client.post("/private/lock"))["unlocked"])


async def test_a_turn_stopped_while_it_waits_for_a_slot(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with locked_app() as env:
        await env.unlock()
        upload = await _upload(env)
        assert await _reached(env, upload) == (200, True, True)
        done = asyncio.Event()

        async def holds_a_slot(_run: Run) -> None:
            _ = await done.wait()

        ahead = [
            env.state.runs.submit(
                kind="chat", owner_id=OPERATOR_ID, orchestrator=holds_a_slot, conversation_id=None
            )
            for _ in range(env.state.settings.run_max_concurrency)
        ]
        await asyncio.sleep(0)
        run_id = await _send(env, upload)
        run = env.state.runs.get(run_id)
        assert run is not None and run.status.value == "queued"
        assert (await env.client.post(f"/runs/{run_id}/cancel")).status_code == 202
        await run.wait()

        await _lock(env)
        assert await _reached(env, upload) == (403, False, False)
        done.set()
        for other in ahead:
            await other.wait()


async def test_a_turn_that_fails_while_it_is_prepared(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with locked_app() as env:
        await env.unlock()
        upload = await _upload(env)

        async def broken(_conversation_id: str) -> NoReturn:
            raise RuntimeError("history unreadable")

        monkeypatch.setattr(env.state.conversations, "model_history", broken)
        run_id = await _send(env, upload)
        run = env.state.runs.get(run_id)
        assert run is not None
        await run.wait()
        assert run.status.value == "error"

        await _lock(env)
        assert await _reached(env, upload) == (403, False, False)


async def test_the_lock_waits_for_a_file_recorded_just_before_it():
    async with locked_app() as env:
        await env.unlock()
        upload = await _upload(env)
        # As a cancel callback records it, with nothing awaited before the lock is asked for.
        _ = env.state.conversations.record(
            env.hidden, [ModelRequest(parts=[UserPromptPart("look")])], attachment_ids=[upload]
        )
        await env.state.private_area.relock()
        assert await _reached(env, upload) == (403, False, False)


async def test_a_lock_that_cannot_settle_its_files_still_locks():
    async with locked_app() as env:
        await env.unlock()

        async def broken() -> NoReturn:
            raise RuntimeError("no database")

        env.state.private_area.before_relock(broken)
        await env.state.private_area.relock()
        assert not env.state.private_area.is_unlocked()


async def test_a_file_that_failed_to_settle_is_settled_by_the_next_lock(
    monkeypatch: pytest.MonkeyPatch,
):
    async with locked_app() as env:
        await env.unlock()
        upload = await _upload(env)

        async def broken(_owner: str, _ids: object) -> NoReturn:
            raise RuntimeError("database is locked")

        with monkeypatch.context() as patched:
            patched.setattr(env.state.conversations, "attachment_privacy", broken)
            _ = env.state.conversations.record(
                env.hidden, [ModelRequest(parts=[UserPromptPart("look")])], attachment_ids=[upload]
            )
            _ = await env.state.upload_privacy.settle_all()
        assert (await env.state.uploads.get(OPERATOR_ID, upload)).private is False
        await _lock(env)
        assert await _reached(env, upload) == (403, False, False)


async def test_a_file_missed_by_an_earlier_process_is_settled_at_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    async with locked_app(home=tmp_path) as env:
        upload = await _upload(env)
        _record(env, env.hidden, upload)
        _ = await env.state.upload_privacy.settle_all()
        await env.state.uploads.set_private(OPERATOR_ID, {upload: False})

    async def broken(_self: UploadPrivacy, _owner: str) -> NoReturn:
        raise RuntimeError("database is locked")

    # A start whose repair fails still opens the workspace, and leaves it to the next.
    with monkeypatch.context() as patched:
        patched.setattr(UploadPrivacy, "settle_private_threads", broken)
        async with client_app(home=tmp_path) as (client, _app):
            assert (await client.get(f"/uploads/{upload}")).status_code == 200
        assert "may still show as ordinary" in caplog.text
    async with client_app(home=tmp_path) as (client, _app):
        assert (await client.get(f"/uploads/{upload}")).status_code == 403


def _record(env: Area, thread: str, upload: str) -> None:
    _ = env.state.conversations.record(
        thread, [ModelRequest(parts=[UserPromptPart("look")])], attachment_ids=[upload]
    )


async def _broken(*_args: object) -> NoReturn:
    raise RuntimeError("database is locked")


@pytest.mark.parametrize("settles", [True, False])
async def test_deleting_a_private_thread_first_files_what_it_was_sent(
    monkeypatch: pytest.MonkeyPatch, settles: bool
):
    async with locked_app() as env:
        await env.unlock()
        upload = await _upload(env)

        async def not_yet() -> set[str]:
            return {env.hidden}

        # The background has not come to it.
        monkeypatch.setattr(env.state.upload_privacy, "settle_all", not_yet)
        if not settles:
            monkeypatch.setattr(env.state.conversations, "attachment_privacy", _broken)
        _record(env, env.hidden, upload)
        assert (await env.client.delete(f"/conversations/{env.hidden}")).status_code == 204
        assert not await env.state.conversations.exists(env.hidden, OPERATOR_ID)
        await _lock(env)
        assert await _reached(env, upload) == (403, False, False)


async def test_an_ordinary_thread_is_deleted_though_its_files_cannot_be_filed(
    monkeypatch: pytest.MonkeyPatch,
):
    async with locked_app() as env:
        upload = await _upload(env)
        _record(env, env.plain, upload)
        monkeypatch.setattr(env.state.upload_privacy, "settle", _broken)
        assert (await env.client.delete(f"/conversations/{env.plain}")).status_code == 204
        assert not await env.state.conversations.exists(env.plain, OPERATOR_ID)
        assert await _reached(env, upload) == (200, True, True)


async def test_a_private_thread_stays_when_its_files_cannot_be_kept_private(
    monkeypatch: pytest.MonkeyPatch,
):
    async with locked_app() as env:
        await env.unlock()
        upload = await _upload(env)
        with monkeypatch.context() as patched:
            patched.setattr(env.state.uploads, "set_private", _broken)
            _record(env, env.hidden, upload)
            with pytest.raises(RuntimeError, match="database is locked"):
                _ = await env.client.delete(f"/conversations/{env.hidden}")
            assert await env.state.conversations.exists(env.hidden, OPERATOR_ID)
        await _lock(env)
        assert await _reached(env, upload) == (403, False, False)


@pytest.mark.parametrize("path", ["edit", "fork"])
async def test_a_file_sent_again_by_an_edit_or_a_fork_stays_private(
    monkeypatch: pytest.MonkeyPatch, path: str
):
    patch_model_resolution(monkeypatch)
    async with locked_app() as env:
        await env.unlock()
        upload = await _upload(env)
        _ = await collect_sse_events(env.client, await _send(env, upload))
        [asked, *_rest] = await env.state.conversations.messages_view(env.hidden)
        if path == "edit":
            sent = await env.client.post(
                "/chat/edit",
                json={
                    "conversation_id": env.hidden,
                    "message_id": asked.id,
                    "prompt": "look again",
                    "attachment_ids": [upload],
                },
            )
            _ = await collect_sse_events(env.client, s(json_body(sent)["run_id"]))
        else:
            assert await env.state.conversations.fork(env.hidden, asked.id, OPERATOR_ID)
        await _lock(env)
        assert await _reached(env, upload) == (403, False, False)


async def test_a_private_file_stays_private_when_its_only_message_goes():
    async with locked_app() as env:
        await env.unlock()
        upload = await _upload(env)
        [message] = env.state.conversations.record(
            env.hidden, [ModelRequest(parts=[UserPromptPart("look")])], attachment_ids=[upload]
        )
        gone = await env.client.delete(f"/conversations/{env.hidden}/messages/{message}")
        assert gone.is_success, gone.text
        await env.state.upload_privacy.reconcile(OPERATOR_ID, [upload])
        await _lock(env)
        assert await _reached(env, upload) == (403, False, False)


async def test_a_file_recorded_just_before_its_thread_is_deleted_is_private():
    async with locked_app() as env:
        await env.unlock()
        upload = await _upload(env)
        _ = env.state.conversations.record(
            env.hidden, [ModelRequest(parts=[UserPromptPart("look")])], attachment_ids=[upload]
        )
        _ = await env.state.conversation_teardown.delete(
            OPERATOR_ID, env.hidden, discard_branch=True
        )
        await _lock(env)
        assert await _reached(env, upload) == (403, False, False)
