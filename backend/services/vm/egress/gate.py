"""The host end of every TCP connection a conversation's machine opens.

smol admits a connection only to a host on the machine's allowlist, then hands it here
(``smol.EgressInterceptor``) with a preamble naming its destination address. Each machine
gets its own listener and token, so the listener knows whose connection it is. The gate:

- refuses an address that is not public;
- refuses any port but 80 and 443 below Full, since no request can be read off it;
- terminates TLS with :class:`~.ca.EgressCA`, whose certificate the machine trusts, and
  requires the name the client asked for, and every request's Host, to be on the
  allowlist, so a shared front end cannot carry a request elsewhere;
- reads each HTTP request and stops an upload (:mod:`.classify`) unless the thread is at
  Full or the operator granted uploads to that host; the stop is recorded for the agent.

The verdict byte answers the guest's connect with the outcome of the gate's own connect to
the destination (smolvm's ``crates/smolvm-protocol/src/intercept.rs``).
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hmac
import ipaddress
import logging
import secrets
import ssl
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from typing import Literal, cast

import h11
import smol
import truststore

from services.egress import domain_covers
from services.workspace import DELEGATION_SEP

from .ca import ALPN, EgressCA
from .classify import RequestHead, upload_reason
from .policy import EgressRules, Stopped, UploadGrants
from .relay import Stream, relay, splice

logger = logging.getLogger(__name__)

_MAGIC = b"SMOLICPT"
_VERSION = 1
_TOKEN_BYTES = 32
#: Magic, version, token, family and port; the address follows.
_HEAD_BYTES = len(_MAGIC) + 1 + _TOKEN_BYTES + 1 + 2
_CONNECTED = 0
#: Linux errnos, which the guest's connect reports; macOS numbers differ.
_ENETUNREACH, _ETIMEDOUT, _ECONNREFUSED, _EHOSTUNREACH = 101, 110, 111, 113
_CONNECT_TIMEOUT_S = 15.0
_PREAMBLE_TIMEOUT_S = 10.0
#: The ports whose requests can be read, and how.
WEB_PORTS: Mapping[int, Literal["http", "https"]] = {80: "http", 443: "https"}
_MAX_STOPS = 50

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address


#: NAT64's well-known prefix: on a network that translates it, the address is the IPv4
#: one in its last 32 bits.
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")


def is_public(address: Address) -> bool:
    """Whether ``address`` is on the internet rather than this computer or its network."""
    if isinstance(address, ipaddress.IPv6Address) and address in _NAT64:
        address = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return address.is_global and not address.is_multicast


def _verdict(exc: OSError) -> int:
    if isinstance(exc, TimeoutError):
        return _ETIMEDOUT
    match exc.errno:
        case errno.ENETUNREACH:
            return _ENETUNREACH
        case errno.EHOSTUNREACH:
            return _EHOSTUNREACH
        case _:
            return _ECONNREFUSED


def upstream_context() -> ssl.SSLContext:
    """How the gate checks the real destination: the host's own trust store, which holds
    any CA the operator's network needs."""
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.set_alpn_protocols(ALPN)
    return context


@dataclass
class _Machine:
    token: bytes
    server: asyncio.Server
    rules: EgressRules
    stops: list[Stopped] = field(default_factory=list[Stopped])
    connections: set[asyncio.Task[None]] = field(default_factory=set[asyncio.Task[None]])

    def stop(self, attempt: str, reason: str, host: str | None = None) -> None:
        logger.info("egress gate: stopped %s: %s", attempt, reason)
        self.stops.append(Stopped(attempt=attempt, reason=reason, host=host))
        del self.stops[:-_MAX_STOPS]


class EgressGate:
    """One interceptor listener per running conversation machine."""

    def __init__(
        self,
        grants: UploadGrants,
        *,
        ca: EgressCA | None = None,
        upstream: ssl.SSLContext | None = None,
        address_allowed: Callable[[Address], bool] = is_public,
        web_ports: Mapping[int, Literal["http", "https"]] = WEB_PORTS,
    ) -> None:
        self._grants: UploadGrants = grants
        self._ca: EgressCA = ca or EgressCA()
        self._upstream: ssl.SSLContext = upstream or upstream_context()
        self._address_allowed: Callable[[Address], bool] = address_allowed
        self._web_ports: Mapping[int, Literal["http", "https"]] = web_ports
        self._machines: dict[str, _Machine] = {}
        #: Threads that left Full since a run there started at it.
        self._below_full: set[str] = set()

    @property
    def ca_pem(self) -> str:
        """The certificate each machine adds to its trust store."""
        return self._ca.pem

    async def open(self, key: str, rules: EgressRules) -> smol.EgressInterceptor:
        """Listen for ``key``'s machine and return the binding it boots with."""
        await self.close(key)
        token = secrets.token_bytes(_TOKEN_BYTES)

        async def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await self._serve(key, (reader, writer))

        server = await asyncio.start_server(accept, "127.0.0.1", 0)
        _, port = cast(tuple[str, int], server.sockets[0].getsockname())
        self._machines[key] = _Machine(token=token, server=server, rules=self._capped(key, rules))
        return smol.EgressInterceptor(f"127.0.0.1:{port}", token.hex())

    def update(self, key: str, rules: EgressRules) -> None:
        """Apply ``rules`` to ``key``'s machine from its next request on."""
        machine = self._machines.get(key)
        if machine is not None:
            machine.rules = self._capped(key, rules)

    def leave_full(self, thread: str) -> None:
        """``thread`` left Full: uploads stop passing unasked from its machines (its own,
        and a delegated agent's keyed under it) from their next request on, whatever level
        a run still in flight there started at, until the thread is at Full again."""
        self._below_full.add(thread)
        for key, machine in self._machines.items():
            machine.rules = self._capped(key, machine.rules)

    @property
    def below_full(self) -> frozenset[str]:
        return frozenset(self._below_full)

    def enter_full(self, thread: str) -> None:
        self._below_full.discard(thread)

    async def threads_deleted(
        self, _owner_id: str, thread_ids: Collection[str], _private: frozenset[str]
    ) -> None:
        self._below_full.difference_update(thread_ids)

    def _capped(self, key: str, rules: EgressRules) -> EgressRules:
        if rules.uploads_free and key.partition(DELEGATION_SEP)[0] in self._below_full:
            return replace(rules, uploads_free=False)
        return rules

    async def close(self, key: str) -> None:
        machine = self._machines.pop(key, None)
        if machine is None:
            return
        machine.server.close()
        for task in list(machine.connections):
            _ = task.cancel()
        with contextlib.suppress(Exception):
            await machine.server.wait_closed()

    async def stop(self) -> None:
        for key in list(self._machines):
            await self.close(key)

    def drain(self, key: str) -> list[Stopped]:
        """What ``key``'s machine was stopped from sending since the last drain."""
        machine = self._machines.get(key)
        if machine is None:
            return []
        stops, machine.stops = machine.stops, []
        return stops

    async def _serve(self, key: str, guest: Stream) -> None:
        machine = self._machines.get(key)
        task = asyncio.current_task()
        if machine is None or task is None:
            guest[1].close()
            return
        machine.connections.add(task)
        try:
            await self._connection(machine, guest)
        except OSError, EOFError, asyncio.IncompleteReadError:
            pass
        except h11.ProtocolError as exc:
            # A malformed request from the guest: one line, not a traceback per request.
            logger.info("egress gate: dropped a malformed request from %s: %s", key, exc)
        except Exception:  # one bad connection must not take the listener with it
            logger.exception("egress gate: a connection from %s failed", key)
        finally:
            machine.connections.discard(task)
            guest[1].close()

    async def _connection(self, machine: _Machine, guest: Stream) -> None:
        reader, writer = guest
        head = await asyncio.wait_for(reader.readexactly(_HEAD_BYTES), _PREAMBLE_TIMEOUT_S)
        token = head[len(_MAGIC) + 1 : len(_MAGIC) + 1 + _TOKEN_BYTES]
        family = head[-3]
        if (
            head[: len(_MAGIC)] != _MAGIC
            or head[len(_MAGIC)] != _VERSION
            or not hmac.compare_digest(token, machine.token)
            or family not in (4, 6)
        ):
            return
        port = int.from_bytes(head[-2:])
        address = ipaddress.ip_address(await reader.readexactly(4 if family == 4 else 16))
        if not self._address_allowed(address):
            machine.stop(f"a connection to {address}", "it is not a public address")
            writer.write(bytes([_EHOSTUNREACH]))
            return
        scheme = self._web_ports.get(port)
        if scheme is None and not machine.rules.uploads_free:
            machine.stop(
                f"a connection to {address} port {port}",
                "only web traffic (ports 80 and 443) leaves your computer below Full access",
            )
            writer.write(bytes([_ECONNREFUSED]))
            return
        try:
            upstream = await asyncio.wait_for(
                asyncio.open_connection(str(address), port), _CONNECT_TIMEOUT_S
            )
        except OSError as exc:
            writer.write(bytes([_verdict(exc)]))
            return
        try:
            writer.write(bytes([_CONNECTED]))
            await writer.drain()
            if scheme == "https":
                await self._https(machine, guest, upstream)
            elif scheme == "http":
                await relay(
                    guest,
                    upstream,
                    scheme="http",
                    judge=lambda request: self._judge(machine, request, None),
                )
            else:
                await splice(guest, upstream)
        finally:
            upstream[1].close()

    async def _https(self, machine: _Machine, guest: Stream, upstream: Stream) -> None:
        asked: list[str] = []

        def by_name(sock: ssl.SSLObject, name: str | None, _: ssl.SSLContext) -> None:
            if name:
                asked.append(name.lower())
                sock.context = self._ca.context_for(name.lower())

        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.minimum_version = ssl.TLSVersion.TLSv1_2
        server.set_alpn_protocols(ALPN)
        server.sni_callback = by_name
        try:
            await guest[1].start_tls(server)
        except ssl.SSLError:
            # A client that doesn't trust the CA (it carries its own roots) ends up here.
            machine.stop("an HTTPS connection", "the client did not accept the VM's certificate")
            return
        if not asked:
            machine.stop("an HTTPS connection", "it named no host")
            return
        name = asked[0]
        if not domain_covers(name, machine.rules.allow_hosts):
            machine.stop(f"a connection to {name}", "it is not on the allowlist")
            return
        await upstream[1].start_tls(self._upstream, server_hostname=name)
        await relay(
            guest,
            upstream,
            scheme="https",
            judge=lambda request: self._judge(machine, request, name),
        )

    async def _judge(
        self, machine: _Machine, request: RequestHead, tls_name: str | None
    ) -> str | None:
        rules = machine.rules
        host = request.host.lower().rstrip(".")
        if not request.target.startswith("/") and not (
            request.method == "OPTIONS" and request.target == "*"
        ):
            # A server routes an absolute-form target by its own host, past the Host header.
            reason = "its request target names a host; send a path"
            machine.stop(request.describe(), reason)
            return reason
        if tls_name is not None and host != tls_name:
            reason = f"its Host header names {host}, not {tls_name}, the host it connected to"
            machine.stop(request.describe(), reason)
            return reason
        if not domain_covers(host, rules.allow_hosts):
            reason = "the host is not on the allowlist"
            machine.stop(request.describe(), reason)
            return reason
        why = upload_reason(request)
        if why is None or rules.uploads_free or self._grants.covers(rules.scratch_key, host):
            return None
        machine.stop(request.describe(), why, host)
        return f"{why}, which needs the operator's approval"
