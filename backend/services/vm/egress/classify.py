"""Which web requests leaving a conversation's machine read, and which send data out.

A read is a GET, HEAD or OPTIONS with no body, plus the few POSTs that tools use to read:
git's fetch negotiation and npm's audit. Everything else (another method, a body, a
protocol upgrade, a git push) is an upload. A query string still reaches an allowlisted
host; the allowlist is what bounds that.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
#: A push starts with this ref advertisement, so it is refused before any pack is built.
_RECEIVE_PACK = re.compile(r"(?:[?&]service=git-receive-pack(?:&|$))|/git-receive-pack(?:\?|$)")


@dataclass(frozen=True, slots=True)
class _KnownRead:
    """A POST that only asks for something: ``host`` covers its subdomains, ``None`` any."""

    host: str | None
    path: re.Pattern[str]

    def matches(self, host: str, path: str) -> bool:
        if self.host is not None and host != self.host and not host.endswith(f".{self.host}"):
            return False
        return self.path.fullmatch(path) is not None


_KNOWN_READS = (
    # Fetch and clone post the object ids they want and have.
    _KnownRead(None, re.compile(r"/[^?]+/git-upload-pack")),
    _KnownRead(
        "registry.npmjs.org",
        re.compile(r"/-/npm/v1/security/(?:audits(?:/quick)?|advisories/bulk)"),
    ),
)


@dataclass(frozen=True, slots=True)
class RequestHead:
    """The parts of one request that decide whether it sends data out."""

    scheme: str
    method: str
    host: str
    #: The request target: path and query.
    target: str
    has_body: bool
    upgrade: bool

    def describe(self) -> str:
        return f"{self.method} {self.scheme}://{self.host}{self.target}"


def upload_reason(head: RequestHead) -> str | None:
    """Why ``head`` sends data out of the machine, or None for a read."""
    if head.upgrade:
        return "it opens a two-way connection"
    if _RECEIVE_PACK.search(head.target):
        return "it pushes to a git repository"
    if head.method in _READ_METHODS and not head.has_body:
        return None
    if head.method == "POST" and any(r.matches(head.host, head.target) for r in _KNOWN_READS):
        return None
    return "it sends data"
