"""A live preview: a dev server the agent runs in its conversation's machine.

The server listens in the machine; a relay there exposes it on the machine's network
address, which smol publishes on a host loopback port. The backend reverse-proxies that
port out to a sandboxed iframe; only this host can reach it.
"""

from __future__ import annotations

from dataclasses import dataclass

#: Written in a `serve` argument, it becomes the preview's base path, so a dev server that
#: takes a base (`vite --base`, Next's `basePath`) serves root-relative assets and its
#: hot-reload socket under the proxy.
BASE_PLACEHOLDER = "{base}"


def preview_path(token: str) -> str:
    return f"/previews/{token}/"


@dataclass(frozen=True)
class PreviewHandle:
    """A running preview: the unguessable token that addresses it, the loopback host port
    the proxy forwards to, and the port the server listens on in its machine."""

    token: str
    host_port: int
    server_port: int
    command: tuple[str, ...]
    #: Whether the server was started under :attr:`path` as its base, so a request keeps
    #: that prefix on its way to it instead of arriving at its root.
    based: bool = False

    @property
    def path(self) -> str:
        """The token-gated route the operator's iframe points at."""
        return preview_path(self.token)

    def upstream_path(self, path: str) -> str:
        """The path a proxied request for ``path`` (below :attr:`path`) asks the server."""
        return (self.path if self.based else "/") + path

    def url_for(self, entry: str | None = None) -> str:
        """The proxy URL for a server ``entry`` path under this preview (e.g.
        ``"index.html"``), or the root when omitted."""
        return self.path + (entry or "").lstrip("/")
