"""Each session folder's transcript, rewritten as a turn ends, never through a link."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from httpx2 import AsyncClient

from routes.deps import app_state
from services.home.transcripts import TRANSCRIPT

from ._helpers import client_app, patch_model_resolution, settle
from ._json import json_body, s


async def _turn(client: AsyncClient, conversation_id: str) -> None:
    body = {"prompt": "plan the garden", "conversation_id": conversation_id}
    created = json_body(await client.post("/chat", json=body))
    async with client.stream("GET", f"/runs/{s(created['run_id'])}/events") as resp:
        async for _ in resp.aiter_lines(max_line_length=None):
            pass


async def test_a_turn_writes_the_sessions_transcript(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with client_app() as (client, app):
        state = app_state(app)
        conv = await state.conversations.create_conversation("operator", title="Garden")
        await _turn(client, conv)
        await settle(app)

        text = (state.scratch.path(conv) / TRANSCRIPT).read_text()
        assert text.startswith("# Garden\n")
        assert "User: plan the garden" in text


async def test_a_planted_link_is_not_followed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    patch_model_resolution(monkeypatch)
    outside = tmp_path / "outside"
    outside.mkdir()
    async with client_app() as (client, app):
        state = app_state(app)
        conv = await state.conversations.create_conversation("operator")
        folder = state.scratch.acquire(conv).ensure_workspace()
        os.symlink(outside, folder / TRANSCRIPT.parent)
        await _turn(client, conv)
        await settle(app)

        assert list(outside.iterdir()) == []
