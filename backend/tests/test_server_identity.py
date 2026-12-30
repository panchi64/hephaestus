"""Which server a base URL reaches, and whose hardware it is."""

from __future__ import annotations

import pytest

from services.server_identity import server_of


@pytest.mark.parametrize(
    ("url", "personal", "loopback"),
    [
        ("http://127.0.0.1:8080/v1", True, True),
        ("http://localhost:1234", True, True),
        ("http://[::1]:1234/v1", True, True),
        ("http://0.0.0.0:1234/v1", True, True),
        ("http://192.168.1.20:11434/v1", True, False),
        ("http://100.101.102.103:8000/v1", True, False),
        ("http://studio.local:8000", True, False),
        ("http://studio:8000", True, False),
        ("https://gpu.tail1234.ts.net/v1", True, False),
        ("https://api.anthropic.com", False, False),
        ("https://8.8.8.8/v1", False, False),
        ("", False, False),
        ("http://[broken", False, False),
    ],
)
def test_whose_hardware_a_server_is(url: str, personal: bool, loopback: bool):
    server = server_of(url)
    assert (server.personal, server.loopback) == (personal, loopback)


def test_every_address_of_one_process_is_one_server():
    addresses = ["http://127.0.0.1:1234/v1", "http://localhost:1234/", "HTTP://[::1]:1234"]
    assert len({server_of(url).origin for url in addresses}) == 1
    assert server_of("https://a.example/v1").origin == server_of("https://a.example:443").origin


def test_another_port_is_another_server():
    assert server_of("http://x:8080/v1").origin != server_of("http://x:8081/v1").origin
