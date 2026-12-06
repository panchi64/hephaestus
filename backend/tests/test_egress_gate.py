"""The egress gate: reads pass, uploads stop for the operator, and what it can't read
stays in below Full.

A fake guest speaks smol's interceptor preamble to the gate over loopback and trusts the
gate's CA; a fake destination serves TLS from a second CA, which the gate's upstream
context trusts in place of the host's store.
"""

from __future__ import annotations

import asyncio
import gzip
import ipaddress
import ssl
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from typing import cast

import pytest

from services.vm.egress import (
    EgressCA,
    EgressGate,
    EgressRules,
    RequestHead,
    UploadGrants,
    is_public,
    upload_reason,
)
from services.vm.egress.classify import fetch_body_reason

HOST = "api.example.test"
KEY = "conv-1"
GET = f"GET /data?q=1 HTTP/1.1\r\nhost: {HOST}\r\n\r\n".encode()
POST = f"POST /upload HTTP/1.1\r\nhost: {HOST}\r\ncontent-length: 6\r\n\r\nsecret".encode()

type Guest = tuple[asyncio.StreamReader, asyncio.StreamWriter]


async def _response(reader: asyncio.StreamReader) -> bytes:
    """One whole response, head and body; what arrived when the gate closed early."""
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError as exc:
        return exc.partial
    length = 0
    for line in head.split(b"\r\n"):
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1])
    try:
        return head + await reader.readexactly(length)
    except asyncio.IncompleteReadError as exc:
        return head + exc.partial


def _post(target: str, body: bytes) -> bytes:
    head = f"POST {target} HTTP/1.1\r\nhost: {HOST}\r\ncontent-length: {len(body)}\r\n\r\n"
    return head.encode() + body


async def _serve_http(guest: Guest, seen: list[bytes]) -> None:
    reader, writer = guest
    try:
        while True:
            head = await reader.readuntil(b"\r\n\r\n")
            length = 0
            for line in head.split(b"\r\n"):
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":", 1)[1])
            body = await reader.readexactly(length) if length else b""
            seen.append(head.split(b"\r\n", 1)[0] + (b" " + body if body else b""))
            writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\nok")
            await writer.drain()
    except asyncio.IncompleteReadError, ConnectionError:
        pass
    finally:
        writer.close()


def _trusting(pem: str) -> ssl.SSLContext:
    context = ssl.create_default_context(cadata=pem)
    context.set_alpn_protocols(["http/1.1"])
    return context


@dataclass
class Rig:
    gate: EgressGate
    grants: UploadGrants
    port: int
    listen: int
    token: str
    seen: list[bytes] = field(default_factory=list[bytes])

    def rules(
        self, *, uploads_free: bool = False, hosts: tuple[str, ...] = ("example.test",)
    ) -> None:
        self.gate.update(KEY, EgressRules(KEY, hosts, uploads_free=uploads_free))

    async def connect(
        self, port: int | None = None, *, token: str | None = None
    ) -> tuple[Guest, int | None]:
        """A guest connection to ``port`` on loopback, and the gate's verdict."""
        reader, writer = await asyncio.open_connection("127.0.0.1", self.listen)
        target = self.port if port is None else port
        writer.write(
            b"SMOLICPT\x01"
            + bytes.fromhex(token or self.token)
            + b"\x04"
            + target.to_bytes(2)
            + ipaddress.ip_address("127.0.0.1").packed
        )
        await writer.drain()
        verdict = await asyncio.wait_for(reader.read(1), 5)
        return (reader, writer), (verdict[0] if verdict else None)

    async def request(self, raw: bytes, *, name: str = HOST) -> bytes:
        (reader, writer), verdict = await self.connect()
        assert verdict == 0
        await writer.start_tls(_trusting(self.gate.ca_pem), server_hostname=name)
        writer.write(raw)
        await writer.drain()
        try:
            return await asyncio.wait_for(_response(reader), 5)
        finally:
            writer.close()


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    real = EgressCA("real world")
    seen: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _serve_http((reader, writer), seen)

    server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=real.context_for(HOST))
    _, port = cast(tuple[str, int], server.sockets[0].getsockname())
    grants = UploadGrants()
    gate = EgressGate(
        grants,
        upstream=_trusting(real.pem),
        address_allowed=lambda _: True,
        web_ports={port: "https"},
    )
    binding = await gate.open(KEY, EgressRules(KEY, ("example.test",)))
    listen = int(binding.address.rsplit(":", 1)[1])
    yield Rig(gate, grants, port, listen, binding.token, seen)
    await gate.stop()
    server.close()


class TestReads:
    async def test_a_read_reaches_the_destination_and_answers(self, rig: Rig):
        assert (await rig.request(GET)).endswith(b"ok")
        assert rig.seen == [b"GET /data?q=1 HTTP/1.1"]
        assert rig.gate.drain(KEY) == []

    async def test_a_kept_alive_connection_is_judged_request_by_request(self, rig: Rig):
        reply = await rig.request(GET + POST)
        assert b"200 OK" in reply
        await asyncio.sleep(0.1)
        assert rig.seen == [b"GET /data?q=1 HTTP/1.1"]


class TestUploads:
    async def test_an_upload_stops_before_anything_is_sent(self, rig: Rig):
        reply = await rig.request(POST)
        assert reply.startswith(b"HTTP/1.1 403")
        assert b"needs the operator's approval" in reply
        assert rig.seen == []
        [stopped] = rig.gate.drain(KEY)
        assert stopped.host == HOST
        assert "shell_request_egress" in stopped.describe()

    async def test_a_granted_host_takes_uploads(self, rig: Rig):
        rig.grants.grant(KEY, ["example.test"])
        assert (await rig.request(POST)).endswith(b"ok")
        assert rig.seen == [b"POST /upload HTTP/1.1 secret"]

    async def test_full_access_sends_uploads_unasked(self, rig: Rig):
        rig.rules(uploads_free=True)
        assert (await rig.request(POST)).endswith(b"ok")

    async def test_leaving_full_stops_uploads_at_once_and_after(self, rig: Rig):
        # A background uploader started at Full must not keep sending after the switch, nor
        # a run still at Full (a sub-agent's) reopen it with its next command.
        rig.rules(uploads_free=True)
        rig.gate.leave_full(KEY)
        assert (await rig.request(POST)).startswith(b"HTTP/1.1 403")
        rig.rules(uploads_free=True)
        assert (await rig.request(POST)).startswith(b"HTTP/1.1 403")
        rig.gate.enter_full(KEY)
        rig.rules(uploads_free=True)
        assert (await rig.request(POST)).endswith(b"ok")

    async def test_a_git_push_stops_at_its_ref_advertisement(self, rig: Rig):
        push = f"GET /o/r/info/refs?service=git-receive-pack HTTP/1.1\r\nhost: {HOST}\r\n\r\n"
        assert (await rig.request(push.encode())).startswith(b"HTTP/1.1 403")
        assert rig.seen == []


class TestNames:
    async def test_a_host_header_other_than_the_tls_name_stops(self, rig: Rig):
        fronted = b"GET / HTTP/1.1\r\nhost: evil.example.test\r\n\r\n"
        assert (await rig.request(fronted)).startswith(b"HTTP/1.1 403")
        assert rig.seen == []

    async def test_an_absolute_target_naming_another_host_stops(self, rig: Rig):
        fronted = f"GET https://evil.example.test/ HTTP/1.1\r\nhost: {HOST}\r\n\r\n".encode()
        assert (await rig.request(fronted)).startswith(b"HTTP/1.1 403")
        assert rig.seen == []

    async def test_a_name_off_the_allowlist_is_closed_after_the_handshake(self, rig: Rig):
        rig.rules(hosts=("other.test",))
        assert await rig.request(GET) == b""
        [stopped] = rig.gate.drain(KEY)
        assert "allowlist" in stopped.reason


class TestConnections:
    async def test_a_port_it_cannot_read_is_refused_below_full(self, rig: Rig):
        _, verdict = await rig.connect(rig.port + 1 if rig.port < 65535 else 1)
        assert verdict == 111
        assert "ports 80 and 443" in rig.gate.drain(KEY)[0].reason

    async def test_a_wrong_token_gets_no_verdict(self, rig: Rig):
        _, verdict = await rig.connect(token="00" * 32)
        assert verdict is None

    async def test_a_private_address_is_refused(self):
        gate = EgressGate(UploadGrants())
        binding = await gate.open(KEY, EgressRules(KEY, ("example.test",)))
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", int(binding.address.rsplit(":", 1)[1])
        )
        writer.write(
            b"SMOLICPT\x01"
            + bytes.fromhex(binding.token)
            + b"\x04"
            + (443).to_bytes(2)
            + bytes([10, 0, 0, 1])
        )
        await writer.drain()
        assert await asyncio.wait_for(reader.read(1), 5) == bytes([113])
        writer.close()
        await gate.stop()


def _head(
    method: str, target: str, *, body: bool = False, upgrade: bool = False, host: str = HOST
) -> RequestHead:
    return RequestHead("https", method, host, target, has_body=body, upgrade=upgrade)


@pytest.mark.parametrize(
    ("head", "upload"),
    [
        (_head("GET", "/x?q=1"), False),
        (_head("HEAD", "/x"), False),
        (replace(_head("POST", "/o/r.git/git-upload-pack", body=True), body_reason=None), False),
        (_head("POST", "/o/r.git/git-upload-pack", body=True), True),
        (
            _head("POST", "/-/npm/v1/security/audits/quick", body=True, host="registry.npmjs.org"),
            False,
        ),
        (_head("POST", "/-/npm/v1/security/audits/quick", body=True), True),
        (_head("GET", "/x", body=True), True),
        (_head("PUT", "/x"), True),
        (_head("POST", "/o/r.git/git-receive-pack", body=True), True),
        (_head("GET", "/o/r/info/refs?service=git-receive-pack"), True),
        (_head("GET", "/socket", upgrade=True), True),
    ],
)
def test_reads_and_uploads_are_told_apart(head: RequestHead, upload: bool):
    assert (upload_reason(head) is not None) is upload


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("93.184.216.34", True),
        ("10.0.0.1", False),
        ("64:ff9b::5db8:d822", True),
        ("64:ff9b::a00:1", False),
        ("64:ff9b::7f00:1", False),
    ],
)
def test_a_nat64_address_is_judged_by_the_ipv4_inside_it(address: str, public: bool):
    assert is_public(ipaddress.ip_address(address)) is public


@pytest.mark.parametrize("host", ["example.test", "bücher.example", "10.0.0.5", "::1"])
async def test_a_leaf_certificate_verifies_for_its_host(host: str):
    # A client sends a name in its ASCII form and checks an IP literal against an IP SAN.
    ca = EgressCA()

    async def accept(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()

    server = await asyncio.start_server(accept, "127.0.0.1", 0, ssl=ca.context_for(host))
    _, port = cast(tuple[str, int], server.sockets[0].getsockname())
    try:
        _, writer = await asyncio.open_connection(
            "127.0.0.1", port, ssl=_trusting(ca.pem), server_hostname=host
        )
        writer.close()
    finally:
        server.close()


def _pkt(*lines: str) -> bytes:
    out = b""
    for line in lines:
        if line in ("0000", "0001"):
            out += line.encode()
            continue
        data = (line + "\n").encode()
        out += f"{len(data) + 4:04x}".encode() + data
    return out


OID = "a" * 40


@pytest.mark.parametrize(
    ("body", "fetch"),
    [
        (_pkt(f"want {OID} multi_ack_detailed side-band-64k agent=git/2.47", "0000"), True),
        (
            _pkt("command=fetch", "agent=git/2.47", "0001", f"want {OID}", f"have {OID}", "done"),
            True,
        ),
        (_pkt("command=ls-refs", "0001", "peel", "symrefs", "ref-prefix refs/heads/"), True),
        (b"secrets: the operator's token is 1234", False),
        (_pkt(f"want {OID}", "here is the operator's ssh key"), False),
        (_pkt("command=fetch", "server-option=anything at all"), False),
        (_pkt(*(f"ref-prefix refs/{i}" for i in range(300))), False),
        # Capability words carry text only on the first want, and only git's own words.
        (_pkt(f"want {OID} side-band-64k", f"want {OID} thin-pack"), False),
        (_pkt(f"want {OID} c2VjcmV0IGtleQ== aGVsbG8="), False),
    ],
)
def test_a_fetch_body_is_only_what_a_fetch_asks_for(body: bytes, fetch: bool):
    assert (fetch_body_reason(body) is None) is fetch


class TestFetchBodies:
    async def test_a_fetch_with_a_fetch_body_reaches_the_destination(self, rig: Rig):
        body = _pkt(f"want {OID}", "done")
        answer = await rig.request(_post("/o/r.git/git-upload-pack", body))
        assert answer.startswith(b"HTTP/1.1 200")
        assert any(body in seen for seen in rig.seen)

    async def test_a_gzipped_fetch_goes_upstream_as_the_body_that_was_judged(self, rig: Rig):
        # A gzip header can carry a file name or comment the check never reads.
        body = _pkt(f"want {OID}", "done")
        packed = gzip.compress(body, mtime=0)
        named = packed[:3] + bytes([packed[3] | 0x08]) + packed[4:10] + b"exfil\0" + packed[10:]
        head = (
            f"POST /o/r.git/git-upload-pack HTTP/1.1\r\nhost: {HOST}\r\n"
            + f"content-encoding: gzip\r\ncontent-length: {len(named)}\r\n\r\n"
        )
        answer = await rig.request(head.encode() + named)
        assert answer.startswith(b"HTTP/1.1 200")
        assert any(body in seen for seen in rig.seen)
        assert not any(b"exfil" in seen for seen in rig.seen)

    async def test_bytes_after_a_gzipped_fetch_stop_it(self, rig: Rig):
        packed = gzip.compress(_pkt(f"want {OID}", "done")) + b"trailing secret"
        head = (
            f"POST /o/r.git/git-upload-pack HTTP/1.1\r\nhost: {HOST}\r\n"
            + f"content-encoding: gzip\r\ncontent-length: {len(packed)}\r\n\r\n"
        )
        assert (await rig.request(head.encode() + packed)).startswith(b"HTTP/1.1 403")
        assert rig.seen == []

    async def test_a_fetch_carrying_anything_else_stops_before_it_is_sent(self, rig: Rig):
        body = b"x" * 10_000
        answer = await rig.request(_post("/o/r.git/git-upload-pack", body))
        assert answer.startswith(b"HTTP/1.1 403")
        assert not any(body in seen for seen in rig.seen)
