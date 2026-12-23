"""What the browser may keep on disk: nothing, unless a route opts in."""

from __future__ import annotations

import io

import httpx2
import pytest
from PIL import Image

from routes.deps import app_state

from ._helpers import client_app, patch_model_resolution
from ._json import json_body, s


async def _upload(client: httpx2.AsyncClient, *, private: bool) -> str:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), "red" if private else "blue").save(out, format="PNG")
    response = await client.post(
        "/uploads",
        files={"file": ("a.png", out.getvalue(), "image/png")},
        data={"private": "true" if private else "false"},
    )
    return s(json_body(response)["id"])


async def test_json_answers_and_refusals_are_not_stored():
    async with client_app() as (client, _app):
        for path in ("/health", "/conversations", "/no-such-route"):
            assert (await client.get(path)).headers["cache-control"] == "no-store"
    async with client_app(auth_enabled=True, passphrase=None) as (client, _app):
        refused = await client.get("/conversations")
        assert refused.status_code == 401
        assert refused.headers["cache-control"] == "no-store"


async def test_an_ordinary_thumbnail_keeps_for_a_day_and_revalidates():
    async with client_app() as (client, _app):
        upload = await _upload(client, private=False)
        first = await client.get(f"/uploads/{upload}/thumbnail")
        again = await client.get(
            f"/uploads/{upload}/thumbnail", headers={"If-None-Match": first.headers["etag"]}
        )
        original = await client.get(f"/uploads/{upload}/content")

    assert first.headers["cache-control"] == "private, max-age=86400"
    assert again.status_code == 304
    assert again.headers["cache-control"] == "private, max-age=86400"
    assert original.headers["cache-control"] == "no-store"


async def test_a_private_upload_is_never_stored():
    async with client_app() as (client, app):
        area = app_state(app).private_area
        await area.set_pin("operator", "4821")
        assert await area.unlock("operator", "4821")
        upload = await _upload(client, private=True)
        thumbnail = await client.get(f"/uploads/{upload}/thumbnail", headers={"If-None-Match": "*"})
        original = await client.get(f"/uploads/{upload}/content")

    for response in (thumbnail, original):
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
    assert "etag" not in thumbnail.headers


async def test_a_run_stream_keeps_its_own_cache_header(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch)
    async with client_app() as (client, _app):
        started = await client.post("/chat", json={"prompt": "say hi"})
        run_id = s(json_body(started)["run_id"])
        async with client.stream("GET", f"/runs/{run_id}/events") as stream:
            headers = stream.headers
            _ = await stream.aread()

    assert headers.get_list("cache-control") == ["no-cache"]
    assert headers["content-type"].startswith("text/event-stream")
