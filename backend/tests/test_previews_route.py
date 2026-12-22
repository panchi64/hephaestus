"""The token-gated preview reverse proxy: HTTP and WebSocket forwarding, the
credential stripping in both directions, token gating, and the auth-gate exemption.

Real upstream servers on loopback ports stand in for a sandbox dev server; a fake
session manager resolves a token to a handle pointing at them."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast, override

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.server import ServerConnection, serve

from app import create_app
from core.config import Settings
from routes.deps import app_state
from services.vm import PreviewHandle, Previews

from ._helpers import client_app


class _FakePreviews:
    """Resolves exactly one token to a handle aimed at a real upstream port."""

    def __init__(
        self, token: str, host_port: int, *, based: bool = False, workspace: str = "thread"
    ) -> None:
        self._workspace: str = workspace
        self._token: str = token
        self._handle: PreviewHandle = PreviewHandle(
            token=token,
            host_port=host_port,
            server_port=8000,
            command=("srv",),
            based=based,
        )

    def resolve(self, token: str) -> PreviewHandle | None:
        return self._handle if token == self._token else None

    def workspace_of(self, token: str) -> str | None:
        return self._workspace if token == self._token else None

    def status(self, token: str) -> str:
        return "running" if token == self._token else "unknown"


def fake_previews(
    token: str, host_port: int, *, based: bool = False, workspace: str = "thread"
) -> Previews:
    """A real ``Previews`` needs a machine to build."""
    fake = _FakePreviews(token, host_port, based=based, workspace=workspace)
    return cast(Previews, cast(object, fake))


async def test_a_private_threads_preview_is_shut_while_locked():
    record: dict[str, str | None] = {}
    with _http_upstream(record) as port:
        async with client_app() as (client, app):
            state = app_state(app)
            await state.private_area.set_pin("operator", "4821")
            thread = await state.conversations.create_conversation("operator", private=True)
            state.previews = fake_previews("tok", port, workspace=f"{thread}/w1")
            state.private_area.lock()

            assert (await client.get("/previews/tok/index.html")).status_code == 403
            status = await client.get("/views/live/status", params={"token": "tok"})
            assert status.status_code == 403

            assert await state.private_area.unlock("operator", "4821")
            assert (await client.get("/previews/tok/index.html")).status_code == 200
            status = await client.get("/views/live/status", params={"token": "tok"})
            assert status.status_code == 200


@contextlib.contextmanager
def _http_upstream(
    record: dict[str, str | None], extra_headers: dict[str, str] | None = None
) -> Generator[int]:
    """A loopback HTTP server that echoes method+path, sets a cookie, and records
    what it received — to prove the proxy strips credentials and cookies.

    ``extra_headers`` lets a test have the upstream assert its own headers (its own
    CSP, say) so the proxy's handling of them is observable."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            record["cookie"] = self.headers.get("cookie")
            record["authorization"] = self.headers.get("authorization")
            record["xfp"] = self.headers.get("x-forwarded-prefix")
            body = f"{self.command} {self.path}".encode()
            self.send_response(200)
            self.send_header("content-type", "text/plain")
            self.send_header("set-cookie", "evil=1")  # must be stripped on the way out
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            _ = self.wfile.write(body)

        @override
        def log_message(self, format: str, *args: object) -> None:  # silence the server
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()


@contextlib.contextmanager
def _ws_upstream() -> Generator[int]:
    """A loopback WebSocket echo server (its own thread + loop)."""
    port_box: dict[str, int] = {}
    started = threading.Event()

    def run() -> None:
        async def main() -> None:
            async def echo(ws: ServerConnection) -> None:
                async for message in ws:
                    await ws.send(message)

            server = await serve(echo, "127.0.0.1", 0)
            port_box["port"] = server.sockets[0].getsockname()[1]
            started.set()
            await asyncio.Future()  # serve until the daemon thread dies with the process

        asyncio.run(main())

    threading.Thread(target=run, daemon=True).start()
    assert started.wait(5)
    yield port_box["port"]


# --- HTTP leg ----------------------------------------------------------------


async def test_http_proxy_forwards_and_strips_credentials():
    record: dict[str, str | None] = {}
    with _http_upstream(record) as port:
        async with client_app() as (client, app):
            app_state(app).previews = fake_previews("tok", port)
            resp = await client.get(
                "/previews/tok/hello?x=1",
                headers={"cookie": "hephaestus_session=secret", "authorization": "Bearer xyz"},
            )
            assert resp.status_code == 200
            assert resp.text == "GET /hello?x=1"  # method, path, and query forwarded
            assert resp.headers["x-content-type-options"] == "nosniff"
            assert "set-cookie" not in {k.lower() for k in resp.headers.keys()}  # not planted on us
    # The operator's credentials never reached the model's server.
    assert record["cookie"] is None
    assert record["authorization"] is None
    assert record["xfp"] == "/previews/tok"  # the prefix is advertised instead


async def test_a_server_started_under_its_preview_path_is_asked_with_that_prefix():
    record: dict[str, str | None] = {}
    with _http_upstream(record, {"location": "/previews/tok/app/"}) as port:
        async with client_app() as (client, app):
            app_state(app).previews = fake_previews("tok", port, based=True)
            resp = await client.get("/previews/tok/src/main.ts")
    assert resp.text == "GET /previews/tok/src/main.ts"
    # A redirect already under the prefix is left there rather than prefixed twice.
    assert resp.headers["location"] == "/previews/tok/app/"


async def test_a_root_redirect_is_pulled_under_the_prefix():
    record: dict[str, str | None] = {}
    with _http_upstream(record, {"location": "http://127.0.0.1:5173/login"}) as port:
        async with client_app() as (client, app):
            app_state(app).previews = fake_previews("tok", port)
            resp = await client.get("/previews/tok/")
    assert resp.headers["location"] == "/previews/tok/login"


async def test_proxied_html_is_sandboxed_by_csp_not_by_the_client():
    # The preview serves agent-authored HTML from the API origin, auth-exempt. Opened
    # top-level, a page that fetches /conversations would be same-origin with the API
    # and the session cookie is samesite=lax — so isolation cannot be left to the
    # frontend choosing a sandboxed iframe. The backend is the enforcement point.
    record: dict[str, str | None] = {}
    with _http_upstream(record) as port:
        async with client_app() as (client, app):
            app_state(app).previews = fake_previews("tok", port)
            resp = await client.get("/previews/tok/index.html")

            csp = resp.headers["content-security-policy"]
            assert csp.startswith("sandbox")
            # allow-same-origin is what would hand the page the API's origin back.
            assert "allow-same-origin" not in csp
            assert resp.headers["x-content-type-options"] == "nosniff"


async def test_a_preview_page_can_send_nothing_off_its_own_origin():
    # The page runs in the operator's browser, outside the VM's egress gate.
    record: dict[str, str | None] = {}
    with _http_upstream(record) as port:
        async with client_app() as (client, app):
            app_state(app).previews = fake_previews("tok", port)
            resp = await client.get("/previews/tok/index.html")
            directives = {
                d.strip().split(" ", 1)[0]: d.strip()
                for d in resp.headers["content-security-policy"].split(";")
            }
            assert directives["connect-src"] == "connect-src 'self'"
            assert directives["form-action"] == "form-action 'self'"
            assert directives["default-src"].startswith("default-src 'self'")
            assert "allow-popups" not in directives["sandbox"]


async def test_upstream_cannot_weaken_the_preview_sandbox():
    # A dev server that sets its own permissive CSP must not be able to relax ours:
    # the upstream header is stripped, never merged.
    record: dict[str, str | None] = {}
    with _http_upstream(record, extra_headers={"content-security-policy": "default-src *"}) as port:
        async with client_app() as (client, app):
            app_state(app).previews = fake_previews("tok", port)
            resp = await client.get("/previews/tok/index.html")
            assert resp.headers["content-security-policy"].startswith("sandbox")
            assert "default-src *" not in resp.headers["content-security-policy"]


async def test_upstream_cannot_make_a_preview_cacheable():
    record: dict[str, str | None] = {}
    with _http_upstream(record, extra_headers={"Cache-Control": "public, max-age=600"}) as port:
        async with client_app() as (client, app):
            app_state(app).previews = fake_previews("tok", port)
            resp = await client.get("/previews/tok/app.js")
            assert resp.headers.get_list("cache-control") == ["no-store"]


async def test_unknown_token_is_404():
    async with client_app() as (client, app):
        app_state(app).previews = fake_previews("tok", 1)
        assert (await client.get("/previews/wrong/x")).status_code == 404


async def test_missing_previews_is_404():
    async with client_app() as (client, app):
        app_state(app).previews = None
        assert (await client.get("/previews/tok/x")).status_code == 404


async def test_previews_subtree_is_public():
    # Auth on, no credentials: a gated route would 401. Reaching the route (404 on
    # an unknown token) proves the token-gated subtree is exempt from the cookie gate.
    async with client_app(auth_enabled=True, passphrase="pw") as (client, app):
        app_state(app).previews = fake_previews("tok", 1)
        assert (await client.get("/previews/wrong/x")).status_code == 404


# --- WebSocket leg -----------------------------------------------------------


def test_ws_proxy_round_trips_text_and_bytes(tmp_path: Path):
    with _ws_upstream() as port:
        settings = Settings(
            db_url="sqlite:///:memory:",
            data_dir=tmp_path,
            auth_enabled=False,
            unlock_passphrase="pw",
        )
        app = create_app(settings)
        with TestClient(app) as client:
            app_state(app).previews = fake_previews("tok", port)
            with client.websocket_connect("/previews/tok/ws") as ws:
                ws.send_text("ping")
                assert ws.receive_text() == "ping"
                ws.send_bytes(b"\x01\x02\x03")
                assert ws.receive_bytes() == b"\x01\x02\x03"


def test_a_private_threads_preview_socket_closes_when_the_area_locks(tmp_path: Path):
    settings = Settings(
        db_url="sqlite:///:memory:",
        data_dir=tmp_path,
        auth_enabled=False,
        unlock_passphrase="pw",
    )
    app = create_app(settings)
    with _ws_upstream() as port, TestClient(app) as client:
        state = app_state(app)
        portal = client.portal
        assert portal is not None

        async def private_thread() -> str:
            await state.private_area.set_pin("operator", "4821")
            return await state.conversations.create_conversation("operator", private=True)

        thread = portal.call(private_thread)
        state.previews = fake_previews("tok", port, workspace=f"{thread}/w1")
        with client.websocket_connect("/previews/tok/ws") as ws:
            ws.send_text("ping")
            assert ws.receive_text() == "ping"
            portal.call(state.private_area.lock)
            closed = ws.receive()
            assert (closed["type"], closed["code"]) == ("websocket.close", 4403)

        with pytest.raises(WebSocketDisconnect) as refused:
            with client.websocket_connect("/previews/tok/ws"):
                pass
        assert refused.value.code == 4403


def test_ws_unknown_token_is_rejected(tmp_path: Path):
    settings = Settings(
        db_url="sqlite:///:memory:",
        data_dir=tmp_path,
        auth_enabled=False,
        unlock_passphrase="pw",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        app_state(app).previews = fake_previews("tok", 1)
        with contextlib.suppress(WebSocketDisconnect):
            with client.websocket_connect("/previews/wrong/ws"):
                pass
