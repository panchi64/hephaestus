"""Relaying one HTTP/1.1 connection from a conversation's machine, request by request.

Each request's head is judged before anything reaches the destination, so a refused upload
sends nothing: the guest gets a 403 that says why, and the connection closes. A git fetch is
a read only by what its body asks for, so its body is read (up to a cap) and judged with the
head. An allowed request goes upstream with its framing re-encoded and its body streamed,
and its response streams back. A protocol switch the judge allowed (a websocket) becomes a
raw pipe after the `101`.
"""

from __future__ import annotations

import asyncio
import contextlib
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import replace

import h11

from .classify import FETCH_BODY_MAX, RequestHead, fetch_body_reason, is_fetch

#: Largest request or response head accepted.
_MAX_HEAD_BYTES = 64 * 1024
_CHUNK = 64 * 1024
#: Headers about this hop, not the message; h11 frames each side itself.
_HOP_BY_HOP = frozenset(
    {
        b"connection",
        b"keep-alive",
        b"proxy-connection",
        b"proxy-authenticate",
        b"proxy-authorization",
        b"te",
        b"trailer",
        b"upgrade",
        b"expect",
    }
)

#: Rules on a request before it is sent: None to send it, or why it is refused.
type Judge = Callable[[RequestHead], Awaitable[str | None]]


class _Side:
    """One end of the relay: its h11 state and its stream."""

    def __init__(
        self,
        role: type[h11.CLIENT] | type[h11.SERVER],
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self.conn: h11.Connection = h11.Connection(role, max_incomplete_event_size=_MAX_HEAD_BYTES)
        self.reader: asyncio.StreamReader = reader
        self.writer: asyncio.StreamWriter = writer

    async def next_event(self) -> h11.Event | None:
        """The next whole event, or None once the protocol switched (h11's ``PAUSED``)."""
        while True:
            event = self.conn.next_event()
            if isinstance(event, h11.Event):
                return event
            if event is h11.PAUSED:
                return None
            self.conn.receive_data(await self.reader.read(_CHUNK))

    async def send(self, event: h11.Event) -> None:
        data = self.conn.send(event)
        if data:
            self.writer.write(data)
            await self.writer.drain()


def _header(headers: list[tuple[bytes, bytes]], name: bytes) -> bytes | None:
    for key, value in headers:
        if key == name:
            return value
    return None


def _forwarded(headers: list[tuple[bytes, bytes]], *, upgrade: bool) -> list[tuple[bytes, bytes]]:
    kept = [(k, v) for k, v in headers if k not in _HOP_BY_HOP]
    if upgrade:
        kept += [(b"connection", b"upgrade"), (b"upgrade", _header(headers, b"upgrade") or b"")]
    return kept


def head_of(request: h11.Request, *, scheme: str) -> RequestHead:
    """What the judge reads off one request."""
    headers = list(request.headers)
    length = _header(headers, b"content-length")
    chunked = b"chunked" in (_header(headers, b"transfer-encoding") or b"").lower()
    connection = (_header(headers, b"connection") or b"").lower()
    host = (_header(headers, b"host") or b"").decode("latin-1")
    return RequestHead(
        scheme=scheme,
        method=request.method.decode("latin-1").upper(),
        host=host.rsplit(":", 1)[0] if not host.endswith("]") else host,
        target=request.target.decode("latin-1"),
        has_body=chunked or (length is not None and length.strip() != b"0"),
        upgrade=b"upgrade" in connection and _header(headers, b"upgrade") is not None,
    )


async def _refuse(guest: _Side, status: int, why: str) -> None:
    body = f"Hephaestus stopped this request: {why}\n".encode()
    headers = [
        (b"content-type", b"text/plain; charset=utf-8"),
        (b"content-length", str(len(body)).encode()),
        (b"connection", b"close"),
    ]
    with contextlib.suppress(h11.LocalProtocolError):
        await guest.send(h11.Response(status_code=status, headers=headers, reason=b"Forbidden"))
        await guest.send(h11.Data(data=body))
        await guest.send(h11.EndOfMessage())


type Stream = tuple[asyncio.StreamReader, asyncio.StreamWriter]


async def splice(a: Stream, b: Stream) -> None:
    """Copy raw bytes both ways until each side closes."""

    async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while data := await reader.read(_CHUNK):
                writer.write(data)
                await writer.drain()
        finally:
            writer.close()

    _ = await asyncio.gather(pipe(a[0], b[1]), pipe(b[0], a[1]))


async def _switch(guest: _Side, upstream: _Side) -> None:
    """Splice both ways after a `101`, starting with what each parser held back."""
    held_up, _ = upstream.conn.trailing_data
    held_down, _ = guest.conn.trailing_data
    if held_up:
        guest.writer.write(held_up)
    if held_down:
        upstream.writer.write(held_down)
    await splice((guest.reader, guest.writer), (upstream.reader, upstream.writer))


async def _read_body(side: _Side) -> bytes | None:
    """A whole request body, or None when the request ended early or ran past
    :data:`FETCH_BODY_MAX`; the connection is then dropped."""
    parts: list[bytes] = []
    size = 0
    while not isinstance(event := await side.next_event(), h11.EndOfMessage):
        if not isinstance(event, h11.Data):
            return None
        size += len(event.data)
        if size > FETCH_BODY_MAX:
            return None
        parts.append(bytes(event.data))
    return b"".join(parts)


def _fetch_body(body: bytes, *, encoding: bytes | None) -> tuple[bytes, str | None]:
    """The fetch body as it will be sent, decompressed, and why it is not a fetch (None
    when it is). What goes upstream is exactly what was judged: a gzip stream can carry
    a file name, a comment or trailing bytes the check would never see."""
    coding = encoding.strip().lower() if encoding is not None else b"identity"
    if coding == b"gzip":
        inflate = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            body = inflate.decompress(body, FETCH_BODY_MAX)
        except zlib.error:
            return b"", "its body is not git's fetch protocol"
        if inflate.unconsumed_tail or not inflate.eof or inflate.unused_data:
            return b"", "its body is not one whole git fetch"
    elif coding != b"identity":
        return b"", "its body is in an encoding a git fetch doesn't use"
    return body, fetch_body_reason(body)


def _framed_for(headers: list[tuple[bytes, bytes]], body: bytes) -> list[tuple[bytes, bytes]]:
    """``headers`` describing ``body`` as sent: plain, with its own length."""
    dropped = {b"content-encoding", b"content-length", b"transfer-encoding"}
    kept = [(name, value) for name, value in headers if name.lower() not in dropped]
    return [*kept, (b"content-length", str(len(body)).encode())]


async def relay(
    guest: Stream,
    upstream: Stream,
    *,
    scheme: str,
    judge: Judge,
) -> None:
    """Relay requests from ``guest`` to ``upstream`` until either side closes."""
    down = _Side(h11.SERVER, *guest)
    up = _Side(h11.CLIENT, *upstream)
    while True:
        event = await down.next_event()
        if not isinstance(event, h11.Request):
            return
        head = head_of(event, scheme=scheme)
        body: bytes | None = None
        if is_fetch(head):
            # A fetch is a read only by what its body asks for, so it is read first.
            if down.conn.they_are_waiting_for_100_continue:
                await down.send(h11.InformationalResponse(status_code=100, headers=[]))
            body = await _read_body(down)
            if body is None:
                return
            encoding = _header(list(event.headers), b"content-encoding")
            body, reason = _fetch_body(body, encoding=encoding)
            head = replace(head, body_reason=reason)
        refusal = await judge(head)
        if refusal is not None:
            await _refuse(down, 403, refusal)
            return
        if down.conn.they_are_waiting_for_100_continue:
            await down.send(h11.InformationalResponse(status_code=100, headers=[]))
        headers = _forwarded(list(event.headers), upgrade=head.upgrade)
        if body is not None:
            headers = _framed_for(headers, body)
        await up.send(h11.Request(method=event.method, target=event.target, headers=headers))
        if body is not None:
            if body:
                await up.send(h11.Data(data=body))
        else:
            while not isinstance(sent := await down.next_event(), h11.EndOfMessage):
                if not isinstance(sent, h11.Data):
                    return
                await up.send(sent)
        await up.send(h11.EndOfMessage())
        while True:
            answer = await up.next_event()
            if isinstance(answer, h11.InformationalResponse):
                if answer.status_code == 101 and head.upgrade:
                    await down.send(
                        h11.InformationalResponse(
                            status_code=101, headers=list(answer.headers), reason=answer.reason
                        )
                    )
                    await _switch(down, up)
                    return
                continue
            if not isinstance(answer, h11.Response):
                return
            await down.send(
                h11.Response(
                    status_code=answer.status_code,
                    headers=_forwarded(list(answer.headers), upgrade=False),
                    reason=answer.reason,
                )
            )
            break
        while not isinstance(part := await up.next_event(), h11.EndOfMessage):
            if not isinstance(part, h11.Data):
                return
            await down.send(part)
        await down.send(h11.EndOfMessage())
        if h11.MUST_CLOSE in (down.conn.our_state, up.conn.our_state, up.conn.their_state):
            return
        try:
            down.conn.start_next_cycle()
            up.conn.start_next_cycle()
        except h11.LocalProtocolError:
            return
