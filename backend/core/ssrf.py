"""Outbound-request guard against server-side request forgery (SSRF).

Any URL the agent hands us to fetch is untrusted: left unchecked it could point at
the loopback interface, the private LAN, or a cloud instance-metadata endpoint and
turn the backend into a confused deputy. Before any outbound fetch — and again on
every redirect hop — the target host is resolved and every resulting address is
checked; if any is non-public the request is refused.

Platform-agnostic: pure stdlib (``socket`` + ``ipaddress``), no OS-specific facility.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from urllib.parse import urlsplit

from core.exceptions import SSRFError

_ALLOWED_SCHEMES = {"http", "https"}
# The cloud instance-metadata address (AWS/GCP/Azure/OpenStack all answer here).
# It is link-local, so ``is_link_local`` already covers it — listed for intent.
_METADATA_ADDRESSES = frozenset({"169.254.169.254", "fd00:ec2::254"})
# Shared address space (RFC 6598) — carrier-grade NAT and Tailscale meshes live
# here. Python's ``is_private`` does NOT cover it, so block it explicitly: on a
# self-hosted LAN it routes to neighbouring hosts the guard is meant to refuse.
_SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")
# `/login;jsessionid=…`
_PATH_PARAMETERS = re.compile(r";[^/]*")


def is_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # Unwrap IPv4-mapped IPv6 (e.g. ::ffff:127.0.0.1) so the v4 checks apply.
    mapped: ipaddress.IPv4Address | None = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or (ip.version == 4 and ip in _SHARED_ADDRESS_SPACE)
        or str(ip) in _METADATA_ADDRESSES
    )


def bare_url(url: str) -> str:
    """``url`` without its credentials, query, fragment or path parameters, any of which can
    hold a secret: the form that may go into a message or a log.

    An "@" past the host means the parser may have cut an unescaped password in two and read
    its first half as the host or port, so nothing of such an address is quoted. The path is
    kept, so one that is itself the secret, such as a webhook's, is quoted.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return "an unreadable address"
    if any("@" in part for part in (parts.path, parts.query, parts.fragment)):
        return "an address with an @ after its host"
    if not host:
        return "an address with no host"
    scheme = f"{parts.scheme}:" if parts.scheme else ""
    name = f"[{host}]" if ":" in host else host
    return f"{scheme}//{name}{port}{_PATH_PARAMETERS.sub('', parts.path)}"


async def assert_public_url(url: str) -> None:
    """Refuse ``url`` unless it is http(s) and every address its host resolves to
    is publicly routable. Raises :class:`SSRFError` otherwise.

    DNS resolution runs in a thread (``getaddrinfo`` is blocking). Call this for
    the initial URL *and* for each redirect ``Location`` before following it — a
    public host can redirect to a private one (open-redirect).

    Known limitation — DNS rebinding: this validates the addresses ``getaddrinfo``
    returns now, but the HTTP client re-resolves the host when it connects, so a
    low-TTL attacker domain could return a public IP here and a private one at
    connect time. Fully closing this needs the connection pinned to the validated
    IP (a custom resolver/transport); until then the guard stops the direct and
    open-redirect cases, not a timed rebind.
    """
    refused = f"refused to fetch {bare_url(url)!r}"
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        # Not chained: the parser's error quotes the part it couldn't read, which in
        # `user:pass/word@host` is the password.
        raise SSRFError(f"{refused}: the address is not valid") from None
    if parts.scheme not in _ALLOWED_SCHEMES:
        # Not quoted: in `token:@host` the parser reads the token as the scheme.
        raise SSRFError(f"{refused}: only http and https addresses are allowed")
    # Embedded credentials (user:pass@host) would be sent to the host as auth —
    # a public host could then harvest a secret the URL was tricked into carrying.
    if parts.username or parts.password:
        raise SSRFError(f"{refused}: URLs with embedded credentials are not allowed")
    if not host:
        raise SSRFError(f"{refused}: no host")

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.run_in_executor(
            None, lambda: socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        )
    except socket.gaierror, UnicodeError:
        # Not chained, and the host is not named again: a `UnicodeError` carries it, and in a
        # misread address it is a piece of the password.
        raise SSRFError(f"{refused}: the host did not resolve") from None

    addresses = {info[4][0] for info in infos}
    if not addresses:
        raise SSRFError(f"{refused}: the host did not resolve")
    for addr in addresses:
        # An address this can't parse is one it can't prove is public, so it is refused
        # rather than passed through — the guard fails closed. (Scoped link-local forms
        # like ``fe80::1%eth0`` do parse, and land in `is_blocked` on their own merits.)
        try:
            parsed = ipaddress.ip_address(addr)
        except ValueError as exc:
            raise SSRFError(
                f"{refused}: the host resolved to unparseable address {addr!r}"
            ) from exc
        if is_blocked(parsed):
            raise SSRFError(f"{refused}: the host resolves to non-public address {addr}")
