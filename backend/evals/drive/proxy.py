"""A pass-through proxy between the platform and the model endpoint that keeps the exact
request Talos received, which the platform itself doesn't store.

Every request is forwarded unchanged and its response streamed back. Once armed, the next
request carrying tools (Talos's turn, not a title or summary call) is written to a file:
the body only, never the headers, which hold the endpoint's key.

Each response's token use is tallied under the bucket set when its request arrived (see
:mod:`.usage`), and with a tokens-per-minute limit, a request waits while the last
minute's prompt tokens are at it.
"""

from __future__ import annotations

import asyncio
import json
import socket
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit

import httpx2
import uvicorn
from pydantic import BaseModel, Field, ValidationError
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import StreamingResponse
from starlette.routing import Route

from .timeline import redact_home
from .usage import Kind, ResponseUsage, TokenWindow, Usage

#: Headers that describe one hop, not the message, so they are never passed along.
_HOP = frozenset(
    {"host", "connection", "keep-alive", "transfer-encoding", "content-length", "upgrade"}
)
#: Replaced by ``identity`` on requests, so the upstream answers uncompressed and the
#: usage events are readable.
_REQUEST_DROP = _HOP | {"accept-encoding"}
_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return cast(tuple[str, int], sock.getsockname())[1]


#: The roles whose messages carry the system prompt and instructions (OpenAI-style bodies).
_PROMPT_ROLES = frozenset({"system", "developer"})


class RequestBody(BaseModel):
    """The parts of a model request the proxy reads; the rest is forwarded untouched."""

    tools: list[object] = Field(default_factory=list)
    model: str = ""
    #: The system prompt and instructions, wherever the provider's format puts them.
    system: object = None
    instructions: object = None
    messages: list[object] = Field(default_factory=list)


def parse_request(body: bytes) -> RequestBody:
    try:
        return RequestBody.model_validate_json(body)
    except ValidationError:
        return RequestBody()


def carries_tools(body: bytes) -> bool:
    return bool(parse_request(body).tools)


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for item in cast(dict[str, object], value).values() for s in _strings(item)]
    if isinstance(value, list):
        return [s for item in cast(list[object], value) for s in _strings(item)]
    return []


def watched_in(request: RequestBody, texts: tuple[str, ...]) -> tuple[str, ...]:
    """Which of ``texts`` the request's prompt or tool definitions carry, compared with
    whitespace collapsed. History and tool results are left out: a file the agent read can
    quote a sentence the prompt no longer holds."""
    if not texts:
        return ()
    prompt = [request.system, request.instructions, request.tools]
    prompt += [
        message
        for message in request.messages
        if isinstance(message, dict)
        and cast(dict[str, object], message).get("role") in _PROMPT_ROLES
    ]
    blobs = [" ".join(s.split()) for s in _strings(prompt)]
    return tuple(text for text in texts if any(" ".join(text.split()) in b for b in blobs))


@dataclass(frozen=True, slots=True)
class Proxied:
    """One request the proxy forwarded: which bucket, endpoint and model it went to, and
    which watched sentences it carried."""

    bucket: str
    endpoint: str
    model: str
    tools: bool
    seen: tuple[str, ...] = ()


class RecordingProxy:
    """``tag`` names the endpoint in :attr:`log`; proxies in one run share ``window``."""

    def __init__(
        self,
        upstream: str,
        *,
        tokens_per_minute: int | None = None,
        tag: str = "",
        window: TokenWindow | None = None,
    ) -> None:
        parts = urlsplit(upstream)
        self._origin: str = f"{parts.scheme}://{parts.netloc}"
        self._path: str = parts.path.rstrip("/")
        self._armed: Path | None = None
        self._bucket: str = ""
        self._usage: dict[str, dict[Kind, Usage]] = {}
        self._tag: str = tag
        self._log: dict[str, list[Proxied]] = {}
        self._watched: tuple[str, ...] = ()
        self.window: TokenWindow = window or TokenWindow(tokens_per_minute or sys.maxsize)
        self._client: httpx2.AsyncClient = httpx2.AsyncClient(timeout=None)
        self._port: int = _free_port()
        app = Starlette(routes=[Route("/{path:path}", self._forward, methods=_METHODS)])
        config = uvicorn.Config(app, host="127.0.0.1", port=self._port, log_level="warning")
        self._server: uvicorn.Server = uvicorn.Server(config)
        self._task: asyncio.Task[None] | None = None

    @property
    def base_url(self) -> str:
        """The upstream's base URL with the proxy in front: same path, local origin."""
        return f"http://127.0.0.1:{self._port}{self._path}"

    def arm(self, target: Path) -> None:
        self._armed = target

    def attribute(self, bucket: str) -> None:
        """Tally the usage of requests from now on under ``bucket``."""
        self._bucket = bucket

    def watch(self, texts: tuple[str, ...]) -> None:
        """Note which of ``texts`` each request from now on carries (``Proxied.seen``)."""
        self._watched = texts

    def take(self, bucket: str) -> dict[Kind, Usage]:
        """``bucket``'s tally so far, removed from the proxy."""
        return self._usage.pop(bucket, {})

    def take_requests(self, bucket: str) -> list[Proxied]:
        """The requests forwarded under ``bucket`` so far, removed from the proxy."""
        return self._log.pop(bucket, [])

    async def start(self) -> None:
        self._task = asyncio.create_task(self._server.serve())
        while not self._server.started:
            if self._task.done():
                self._task.result()
            await asyncio.sleep(0.05)

    async def stop(self) -> None:
        self._server.should_exit = True
        if self._task is not None and not self._task.done():
            await self._task
        await self._client.aclose()

    async def _forward(self, request: Request) -> StreamingResponse:
        body = await request.body()
        parsed = parse_request(body)
        tools = bool(parsed.tools)
        entry = Proxied(
            self._bucket, self._tag, parsed.model, tools, watched_in(parsed, self._watched)
        )
        self._log.setdefault(self._bucket, []).append(entry)
        if self._armed is not None and tools:
            self._armed.parent.mkdir(parents=True, exist_ok=True)
            text = json.dumps(json.loads(body), indent=2) + "\n"
            _ = self._armed.write_text(redact_home(text))
            self._armed = None
        bucket = self._bucket
        kind: Kind = "agent" if tools else "utility"
        while (delay := self.window.wait_s()) > 0:
            print(f"    rate guard: waiting {delay:.0f}s", flush=True)
            await asyncio.sleep(delay)
        query = f"?{request.url.query}" if request.url.query else ""
        upstream = self._client.build_request(
            request.method,
            f"{self._origin}{request.url.path}{query}",
            headers=[
                *((k, v) for k, v in request.headers.items() if k.lower() not in _REQUEST_DROP),
                ("accept-encoding", "identity"),
            ],
            content=body,
        )
        response = await self._client.send(upstream, stream=True)
        reader = ResponseUsage(
            self._origin,
            stream="text/event-stream" in response.headers.get("content-type", ""),
            on_start=self.window.add,
        )

        async def relay() -> AsyncIterator[bytes]:
            try:
                async for chunk in response.aiter_raw():
                    reader.feed(chunk)
                    yield chunk
            finally:
                if (read := reader.finish()) is not None:
                    self._usage.setdefault(bucket, {}).setdefault(kind, Usage()).add(*read)

        return StreamingResponse(
            relay(),
            status_code=response.status_code,
            headers={k: v for k, v in response.headers.items() if k.lower() not in _HOP},
            background=BackgroundTask(response.aclose),
        )
