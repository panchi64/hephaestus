"""Any of the app's event streams, carried over a WebSocket.

Browsers allow six HTTP/1.1 connections to a host across all windows, and an open event
stream holds one for as long as it lasts. They count WebSockets apart. So the browser names
the stream it wants on a socket, and the ``GET`` for it runs through the whole app here: its
authentication, its route and its Private-area guard are the ones every other client meets.

The first message is a :class:`StreamRequest`. The first answer is ``{status, body}``, the body
only for a refusal. The event stream's bytes follow, unchanged, until the socket closes.
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import suppress
from typing import cast

from fastapi import APIRouter, WebSocket
from pydantic import BaseModel, ValidationError
from starlette.datastructures import Headers
from starlette.types import Message, Scope
from starlette.websockets import WebSocketDisconnect

from core.tasks import STOP_TIMEOUT_S, cancel_and_wait
from routes import deps

logger = logging.getLogger(__name__)

router = APIRouter(tags=["streams"])

HELLO_TIMEOUT_S = 10.0
#: The close code for a first message that never came or made no sense.
BAD_REQUEST_CODE = 4400


class StreamRequest(BaseModel):
    path: str
    #: Here rather than in the URL, which is logged.
    token: str | None = None
    last_event_id: int | None = None


def _from_our_page(websocket: WebSocket) -> bool:
    """CORS does not cover WebSockets: without this any website could open one to localhost.
    A client that is not a browser sends no ``Origin``, and a page served from the API's own
    address needs no CORS entry."""
    origin = websocket.headers.get("origin")
    allowed = deps.app_state(websocket).settings.cors_origins
    if origin is None or origin in allowed or "*" in allowed:
        return True
    _, _, page_host = origin.partition("://")
    return page_host != "" and page_host == websocket.headers.get("host", "").lower()


@router.websocket("/stream")
async def stream_socket(websocket: WebSocket) -> None:
    if not _from_our_page(websocket):
        logger.warning(
            "Refused a live stream to a page at %r. If that is this app's own address, add it to "
            + "HEPHAESTUS_CORS_ORIGINS.",
            websocket.headers.get("origin"),
        )
        await websocket.close()  # before `accept`, so the handshake is refused
        return
    await websocket.accept()
    try:
        async with asyncio.timeout(HELLO_TIMEOUT_S):
            wanted = StreamRequest.model_validate_json(await websocket.receive_text())
    except WebSocketDisconnect:
        return
    except TimeoutError, ValidationError:
        await websocket.close(code=BAD_REQUEST_CODE)
        return
    gone = asyncio.Event()
    watch = asyncio.create_task(_until_gone(websocket, gone))
    try:
        await _Carrier(websocket, gone).run(wanted)
    finally:
        await cancel_and_wait(watch, STOP_TIMEOUT_S)
    with suppress(RuntimeError, WebSocketDisconnect):  # the client may have left first
        await websocket.close()


async def _until_gone(websocket: WebSocket, gone: asyncio.Event) -> None:
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass
    gone.set()


def _request_scope(websocket: WebSocket, wanted: StreamRequest) -> Scope:
    """The ``GET`` for ``wanted``. It carries nothing else of the handshake, the session cookie
    above all: a browser attaches that whichever page opened the socket."""
    path, _, query = wanted.path.partition("?")
    headers = [(b"accept", b"text/event-stream")]
    if wanted.token:
        headers.append((b"authorization", f"Bearer {wanted.token}".encode("latin-1", "replace")))
    if wanted.last_event_id is not None:
        headers.append((b"last-event-id", str(wanted.last_event_id).encode()))
    return {
        "type": "http",
        # Below 2.4 a streaming response listens for the client leaving, which `gone` tells it.
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": query.encode(),
        "headers": headers,
        "client": websocket.scope.get("client"),
        "server": websocket.scope.get("server"),
        "state": {},
    }


class _Carrier:
    """Runs one request through the app and puts its answer on the socket."""

    def __init__(self, websocket: WebSocket, gone: asyncio.Event) -> None:
        self._websocket: WebSocket = websocket
        self._gone: asyncio.Event = gone
        self._asked: bool = False
        self._status: int = 500
        self._streams: bool = False
        self._refusal: bytes = b""

    async def run(self, wanted: StreamRequest) -> None:
        app = deps.app_of(self._websocket)
        await app(_request_scope(self._websocket, wanted), self._receive, self._send)

    async def _receive(self) -> Message:
        if not self._asked:
            self._asked = True
            return {"type": "http.request", "body": b"", "more_body": False}
        _ = await self._gone.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: Message) -> None:
        with suppress(RuntimeError, WebSocketDisconnect):  # the client left
            await self._relay(message)

    async def _relay(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            self._status = cast(int, message["status"])
            headers = cast("list[tuple[bytes, bytes]]", message["headers"])
            kind = Headers(raw=headers).get("content-type", "")
            self._streams = self._status == 200 and kind.startswith("text/event-stream")
            if self._streams:
                await self._websocket.send_text(json.dumps({"status": self._status}))
            return
        body = cast(bytes, message.get("body", b""))
        if self._streams:
            if body:
                await self._websocket.send_bytes(body)
        elif self._status >= 400:
            self._refusal += body
            if not message.get("more_body", False):
                answer = {"status": self._status, "body": self._refusal.decode(errors="replace")}
                await self._websocket.send_text(json.dumps(answer))
        elif not message.get("more_body", False):
            # A socket carries event streams only; the rest of the API is plain HTTP.
            detail = json.dumps({"detail": "This address isn't an event stream."})
            await self._websocket.send_text(json.dumps({"status": 400, "body": detail}))
