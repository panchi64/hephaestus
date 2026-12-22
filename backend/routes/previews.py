"""Live-preview reverse proxy — the token-gated window into a dev server in a VM.

The agent runs a dev server in its conversation's VM (``services/vm/previews.py``); this
forwards the operator's browser to it. The address carries an unguessable per-preview **token**
(``/previews/{token}/…``) which *is* the credential, and the token rides every
relative subresource load automatically. So this subtree is exempt from the cookie
gate (see ``core/auth``) — it only ever proxies to a loopback preview server,
never to operator data. It is *not* exempt from the vault-locked gate: locking takes
the preview offline with everything else.

The opaque origin the frontend's sandboxed iframe provides is also enforced here, as a
``Content-Security-Policy: sandbox`` without ``allow-same-origin`` on every proxied
response — so agent-authored HTML is isolated from the API origin however it is opened,
not only when the frontend happens to frame it correctly.

Both legs are byte-transparent: HTTP via a streaming ``httpx2`` proxy, WebSocket via
a ``websockets`` bridge (so Vite/HMR live-reload works). The operator's credentials
are never forwarded inward, and the preview can't set cookies on the API origin.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import aclosing, suppress
from dataclasses import dataclass

import httpx2
from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from starlette.responses import StreamingResponse
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

from core.exceptions import PrivateAreaLocked
from core.shutdown import ends_on_shutdown, wait_shutdown
from routes import deps
from routes.private_stream import LOCK_POLL_S, hidden_check, until_hidden
from services.vm import PreviewHandle
from services.workspace import scratch_key

router = APIRouter(prefix="/previews", tags=["previews"])

_HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]

# Connection-scoped headers a proxy must not forward (RFC 7230 §6.1).
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# Inbound: never leak the operator's credentials to the model's server.
_STRIP_REQUEST = _HOP_BY_HOP | {"cookie", "authorization", "host"}
# Outbound: the preview must not plant cookies on the API origin, and a server
# default of `x-frame-options: deny` must not block the iframe this feature renders
# into (the sandboxed iframe is the isolation boundary, not a framing header). The
# upstream's own CSP is dropped so it can't weaken or complicate ours below.
_STRIP_RESPONSE = _HOP_BY_HOP | {
    "set-cookie",
    "x-frame-options",
    "content-security-policy",
    "content-security-policy-report-only",
}

# Enforced here, not assumed of the frontend's iframe. `sandbox` without
# `allow-same-origin` keeps agent-authored HTML out of the API's origin (no session cookie,
# no credentialed fetch). The fetch directives keep it from sending what it read anywhere
# but its own preview: the page runs in the operator's browser, outside the VM's egress
# gate. `'self'` is the preview URL's origin, so the proxy and its HMR websocket still work.
_PREVIEW_POLICY = (
    "sandbox allow-scripts allow-forms allow-modals allow-downloads; "
    "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:; "
    "connect-src 'self'; form-action 'self'; frame-src 'self'; base-uri 'self'; "
    "webrtc 'block'"
)


#: The WebSocket close code for a preview whose private thread is locked.
_LOCKED_CODE = 4403


@dataclass(frozen=True)
class _Preview:
    handle: PreviewHandle
    #: Whether its thread is private and the area locked, asked again as a stream runs. The
    #: token is the only credential here, so there is no session to tell the operator by.
    locked: Callable[[], Awaitable[bool]]


async def _preview(request_or_ws: Request | WebSocket, token: str) -> _Preview | None:
    previews = deps.previews(request_or_ws)
    handle = previews.resolve(token) if previews is not None else None
    if previews is None or handle is None:
        return None
    area = deps.private_area(request_or_ws)
    workspace = previews.workspace_of(token)

    async def is_private() -> bool:
        return workspace is not None and await area.is_private(scratch_key(workspace))

    return _Preview(handle, hidden_check(area.is_unlocked, is_private))


async def _until_locked(locked: Callable[[], Awaitable[bool]]) -> None:
    while not await locked():
        await asyncio.sleep(LOCK_POLL_S)


def _rewrite_location(value: str, prefix: str) -> str:
    """Pull a redirect that points at the upstream (or site root) back under the
    token prefix, so the browser stays inside the preview. A server started under the
    prefix as its base already redirects within it."""
    for scheme in ("http://", "https://"):
        if value.startswith(scheme):
            rest = value[len(scheme) :]
            slash = rest.find("/")
            value = rest[slash:] if slash != -1 else "/"
            break
    else:
        if not value.startswith("/"):
            return value
    if value == prefix or value.startswith(f"{prefix}/"):
        return value
    return prefix + value


def _response_headers(headers: httpx2.Headers, prefix: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in headers.items():
        lower = key.lower()
        if lower in _STRIP_RESPONSE:
            continue
        out[key] = _rewrite_location(value, prefix) if lower == "location" else value
    out["x-content-type-options"] = "nosniff"
    out["content-security-policy"] = _PREVIEW_POLICY
    # The page a thread's VM serves is never cached, whatever the dev server asks for.
    for key in [k for k in out if k.lower() in ("cache-control", "expires")]:
        del out[key]
    out["cache-control"] = "no-store"
    return out


@router.api_route("/{token}/{path:path}", methods=_HTTP_METHODS)
async def proxy_http(token: str, path: str, request: Request) -> Response:
    preview = await _preview(request, token)
    if preview is None:
        raise HTTPException(status_code=404, detail="preview not found")
    if await preview.locked():
        raise PrivateAreaLocked
    handle = preview.handle

    prefix = f"/previews/{token}"
    client: httpx2.AsyncClient = deps.preview_client(request)
    url = httpx2.URL(
        scheme="http",
        host="127.0.0.1",
        port=handle.host_port,
        path=handle.upstream_path(path),
        query=request.url.query.encode("ascii") or None,
    )
    headers = [
        (k, v) for k, v in request.headers.raw if k.decode("latin-1").lower() not in _STRIP_REQUEST
    ]
    headers.append((b"x-forwarded-prefix", prefix.encode("ascii")))
    upstream = client.build_request(request.method, url, headers=headers, content=request.stream())
    try:
        response = await client.send(upstream, stream=True)
    except httpx2.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"preview server error: {exc}") from exc

    async def _body():
        # The finally returns the upstream connection to the pool even when the
        # operator's browser disconnects mid-stream — Starlette aclose()s this
        # generator on disconnect, whereas a background task only runs on a clean
        # finish, so without it a navigated-away stream would leak a connection.
        try:
            chunks = until_hidden(ends_on_shutdown(response.aiter_raw()), preview.locked)
            async with aclosing(chunks):
                async for chunk in chunks:
                    yield chunk
        finally:
            await response.aclose()

    return StreamingResponse(
        _body(),
        status_code=response.status_code,
        headers=_response_headers(response.headers, prefix),
    )


@router.websocket("/{token}/{path:path}")
async def proxy_ws(websocket: WebSocket, token: str, path: str) -> None:
    preview = await _preview(websocket, token)
    if preview is None:
        await websocket.close(code=4404)
        return
    if await preview.locked():
        await websocket.close(code=_LOCKED_CODE)
        return
    handle = preview.handle

    query = websocket.url.query
    upstream_url = f"ws://127.0.0.1:{handle.host_port}{handle.upstream_path(path)}" + (
        f"?{query}" if query else ""
    )
    subprotocols = websocket.scope.get("subprotocols") or None
    try:
        upstream = await ws_connect(upstream_url, subprotocols=subprotocols, open_timeout=10)
    except OSError, ConnectionClosed, TimeoutError, InvalidHandshake:
        await websocket.close(code=1011)
        return

    async with upstream:
        await websocket.accept(subprotocol=upstream.subprotocol)
        await _bridge(websocket, upstream, preview.locked)


async def _bridge(
    client_ws: WebSocket, upstream: ClientConnection, locked: Callable[[], Awaitable[bool]]
) -> None:
    """Pump frames both ways until either side closes or the thread locks."""

    async def client_to_upstream() -> None:
        try:
            while True:
                message = await client_ws.receive()
                if message["type"] == "websocket.disconnect":
                    return
                text: object = message.get("text")
                data: object = message.get("bytes")
                if isinstance(text, str):
                    await upstream.send(text)
                elif isinstance(data, bytes):
                    await upstream.send(data)
        except WebSocketDisconnect, ConnectionClosed:
            return

    async def upstream_to_client() -> None:
        try:
            async for message in upstream:
                if isinstance(message, str):
                    await client_ws.send_text(message)
                else:
                    await client_ws.send_bytes(message)
        except WebSocketDisconnect, ConnectionClosed:
            return

    lock = asyncio.create_task(_until_locked(locked))
    tasks = [
        asyncio.create_task(client_to_upstream()),
        asyncio.create_task(upstream_to_client()),
        # A hot-reload socket never closes on its own; shutdown is what ends it.
        asyncio.create_task(wait_shutdown()),
        lock,
    ]
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        _ = task.cancel()
    # Await the cancelled side so its teardown finishes and no exception is orphaned.
    _ = await asyncio.gather(*pending, return_exceptions=True)
    if lock in done:
        with suppress(RuntimeError, WebSocketDisconnect):  # the client may have left first
            await client_ws.close(code=_LOCKED_CODE)
