"""The SSRF guard: refuse outbound fetches to non-public addresses or bad schemes."""

from __future__ import annotations

import socket
from typing import NoReturn

import pytest

from core.exceptions import SSRFError
from core.ssrf import assert_public_url, bare_url


def _resolves_to(monkeypatch: pytest.MonkeyPatch, ip: str) -> None:
    """Pin DNS resolution so the guard sees ``ip`` for any host (offline + hermetic)."""

    def fake_getaddrinfo(
        _host: object, port: int | None, *_args: object, **_kwargs: object
    ) -> list[tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[str, int]]]:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


async def test_allows_a_public_address(monkeypatch: pytest.MonkeyPatch):
    _resolves_to(monkeypatch, "93.184.216.34")  # example.com
    await assert_public_url("https://example.com/page")  # no raise


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",  # loopback
        "10.0.0.5",  # private (RFC1918)
        "192.168.1.10",  # private
        "169.254.169.254",  # link-local / cloud metadata
        "::1",  # IPv6 loopback
        "fc00::1",  # IPv6 unique-local
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "100.64.0.1",  # CGNAT / shared address space (RFC 6598)
        "0.0.0.0",  # unspecified
    ],
)
async def test_blocks_non_public_addresses(monkeypatch: pytest.MonkeyPatch, ip: str):
    _resolves_to(monkeypatch, ip)
    with pytest.raises(SSRFError):
        await assert_public_url("http://target.example/")


async def test_blocks_urls_with_embedded_credentials(monkeypatch: pytest.MonkeyPatch):
    # Host is public, but the userinfo would be sent as auth to it — refuse outright.
    _resolves_to(monkeypatch, "93.184.216.34")
    with pytest.raises(SSRFError):
        await assert_public_url("http://secret:token@public.example/")


async def test_blocks_non_http_schemes(monkeypatch: pytest.MonkeyPatch):
    _resolves_to(monkeypatch, "93.184.216.34")
    for url in ("ftp://example.com/x", "file:///etc/passwd", "gopher://example.com"):
        with pytest.raises(SSRFError):
            await assert_public_url(url)


async def test_blocks_unresolvable_host(monkeypatch: pytest.MonkeyPatch):
    def boom(*_args: object, **_kwargs: object) -> NoReturn:
        raise socket.gaierror("name resolution failed")

    monkeypatch.setattr(socket, "getaddrinfo", boom)
    with pytest.raises(SSRFError, match="https://does-not-resolve.example/.*did not resolve"):
        await assert_public_url("https://does-not-resolve.example/")


#: Addresses holding "s3cret" or "hunter", whole or cut in two, where the parser may put a
#: piece of it in any part.
NASTY = [
    "https://bob:s3cret@host.example/",
    "https://s3cret@host.example/",
    "https://bob:s3cret/hunter@host.example/",
    "https://bob:2024/s3cret@host.example/",
    "https://bob:2024/s3cret@host.example:8443/cal/",
    "https://s3cret/hunter@host.example/",
    "https://s3cret.example/hunter@host.example/",
    "https://s3cret?hunter@host.example/",
    "https://s3cret#hunter@host.example/",
    "https://bob:2024?s3cret@host.example/",
    "https://bob:2024#s3cret@host.example/",
    "https://bob:12@s3cret/hunter@host.example/",
    "https://me@mail.example:12/s3cret@host.example/",
    "https://me@mail.example:s3cret/hunter@host.example/",
    "https://bob:s3cret hunter@host.example/",
    "https://bob:20\n24/s3cret@host.example/",
    "https://bob:20\\24/s3cret@host.example/",
    "https://bob:[s3cret@host.example/",
    "https://bob:99999/s3cret@host.example/",
    "https:/bob:s3cret@host.example/",
    "https:bob:s3cret@host.example/",
    "https:///bob:s3cret@host.example/",
    "https:\\\\bob:s3cret@host.example/",
    "//bob:s3cret@host.example/",
    "bob:s3cret@host.example/",
    "s3cret:@host.example/",
    "s3cret:hunter",
    "https://host.example/login?token=s3cret",
    "https://host.example/#s3cret",
    "https://host.example/login;jsessionid=s3cret/next;v=hunter",
    f"https://{'s3cret' * 20}/hunter@host.example/",
]


@pytest.mark.parametrize("url", NASTY)
async def test_no_message_quotes_a_secret_from_an_address(url: str):
    assert "s3cret" not in bare_url(url) and "hunter" not in bare_url(url)


@pytest.mark.parametrize("url", [u for u in NASTY if "://host.example" not in u])
async def test_no_refusal_quotes_a_secret_from_an_address(
    monkeypatch: pytest.MonkeyPatch, url: str
):
    def unresolvable(host: str, *_args: object, **_kwargs: object) -> NoReturn:
        _ = host.encode("idna")
        raise socket.gaierror("name resolution failed")

    monkeypatch.setattr(socket, "getaddrinfo", unresolvable)
    with pytest.raises(SSRFError) as refusal:
        await assert_public_url(url)
    told = f"{refusal.value}{refusal.value.__cause__}"
    assert "s3cret" not in told and "hunter" not in told


@pytest.mark.parametrize(
    ("url", "quoted"),
    [
        ("https://host.example:8443/cal/me/?a=1#b", "https://host.example:8443/cal/me/"),
        ("https://bob:pw@host.example/cal/", "https://host.example/cal/"),
        ("https://host.example/a;v=1/b", "https://host.example/a/b"),
        ("https://[2001:db8::1]:8443/", "https://[2001:db8::1]:8443/"),
        ("//host.example/cal", "//host.example/cal"),
        ("https://host.example/users/me@mail.example/", "an address with an @ after its host"),
    ],
)
def test_a_quoted_address_keeps_what_is_safe(url: str, quoted: str):
    assert bare_url(url) == quoted
