"""Which machine a model endpoint's base URL reaches, read off the address alone."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlsplit

#: Carrier-grade NAT space, where Tailscale peers live; ``is_private`` leaves it out.
_SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")
_PERSONAL_SUFFIXES = (".local", ".localhost", ".lan", ".internal", ".home.arpa", ".ts.net")
_DEFAULT_PORTS = {"http": 80, "https": 443}


@dataclass(frozen=True)
class Server:
    """The process behind a base URL."""

    #: The same for every address of one process: scheme, host and port.
    origin: str
    #: On this computer or its own network, so its capacity is somebody's hardware.
    personal: bool
    #: On this computer.
    loopback: bool


def server_of(base_url: str) -> Server:
    """The server ``base_url`` addresses. The path is ignored, since one process serves the
    root and ``/v1`` alike, and every loopback name is one host."""
    try:
        parts = urlsplit(base_url.strip())
        host = (parts.hostname or "").rstrip(".").lower()
        port = parts.port or _DEFAULT_PORTS.get(parts.scheme.lower(), 0)
    except ValueError:
        return Server(origin=base_url, personal=False, loopback=False)
    personal, loopback = _reach(host)
    name = "localhost" if loopback else host
    return Server(f"{parts.scheme.lower()}://{name}:{port}", personal, loopback)


def _reach(host: str) -> tuple[bool, bool]:
    """Whether ``host`` is personal, and whether it is loopback."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if host == "localhost" or host.endswith(".localhost"):
            return True, True
        return bool(host) and ("." not in host or host.endswith(_PERSONAL_SUFFIXES)), False
    # `0.0.0.0` reaches this computer when dialled.
    if address.is_loopback or address.is_unspecified:
        return True, True
    shared = address.version == 4 and address in _SHARED_ADDRESS_SPACE
    return address.is_private or address.is_link_local or shared, False
