"""Which web requests leaving a conversation's machine read, and which send data out.

A read is a GET, HEAD or OPTIONS with no body, plus the few POSTs that tools use to read:
git's fetch negotiation, when its body is that and nothing else, and npm's audit.
Everything else (another method, a body, a protocol upgrade, a git push) is an upload. A
query string, or the object ids a fetch names, still reach an allowlisted host; the
allowlist is what bounds that.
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


#: Fetch and clone post the object ids they want and have; the body is checked too.
_UPLOAD_PACK = re.compile(r"/[^?]+/git-upload-pack")

_KNOWN_READS = (
    _KnownRead(
        "registry.npmjs.org",
        re.compile(r"/-/npm/v1/security/(?:audits(?:/quick)?|advisories/bulk)"),
    ),
)

#: The largest fetch body read before judging it; a big repository's negotiation fits.
FETCH_BODY_MAX = 8 * 1024 * 1024
_OID = r"[0-9a-f]{40}(?:[0-9a-f]{24})?"
_REF = r"[A-Za-z0-9._/@{}^~-]{1,256}"
#: Git's own version string, as protocol v2 sends it ("git/2.54.0 (Apple Git-157)").
_AGENT = r"agent=[A-Za-z0-9._/+() -]{1,128}"
#: The capabilities protocol v0 names on a request's first want line, git's own words.
_CAP = (
    r"(?:multi_ack(?:_detailed)?|no-done|thin-pack|side-band(?:-64k)?|ofs-delta|shallow"
    + r"|deepen-since|deepen-not|deepen-relative|no-progress|include-tag|filter"
    + r"|allow-(?:tip|reachable)-sha1-in-want|object-format=sha(?:1|256)"
    + r"|agent=[A-Za-z0-9._/+()-]{1,64}|session-id=[A-Za-z0-9._-]{1,64})"
)
_FIRST_WANT = re.compile(rf"want {_OID}(?: {_CAP}){{0,24}}")
#: Every line git's fetch and ls-refs send (protocol v0 to v2), each with its argument
#: held to its own shape, so a body can't carry free text.
_FETCH_LINE = re.compile(
    rf"want {_OID}|have {_OID}|shallow {_OID}|oid {_OID}|done|deepen \d{{1,10}}"
    + rf"|deepen-since \d{{1,12}}|deepen-not {_REF}|deepen-relative|want-ref {_REF}"
    + r"|filter [A-Za-z0-9:+.=-]{1,64}|thin-pack|no-progress|include-tag|ofs-delta"
    + r"|sideband-all|wait-for-done|packfile-uris [a-z0-9,]{1,32}|size|peel|symrefs|unborn"
    + rf"|ref-prefix {_REF}|command=(?:fetch|ls-refs|object-info)|{_AGENT}"
    + r"|object-format=sha(?:1|256)|session-id=[A-Za-z0-9._-]{1,128}"
)
#: Lines whose argument is a name rather than an object id, held to a few per request.
_NAMED = ("deepen-not ", "want-ref ", "ref-prefix ")
_MAX_NAMED = 256


def is_fetch(head: RequestHead) -> bool:
    """Whether ``head`` is git's fetch negotiation, whose body is judged before it goes."""
    return head.method == "POST" and _UPLOAD_PACK.fullmatch(head.target) is not None


def fetch_body_reason(body: bytes) -> str | None:
    """Why a fetch body is not one: None when it is pkt-lines of git's fetch protocol and
    nothing else."""
    named = 0
    capabilities_named = False
    at = 0
    while at < len(body):
        try:
            size = int(body[at : at + 4], 16)
        except ValueError:
            return "its body is not git's fetch protocol"
        if size in (0, 1, 2):
            at += 4
            continue
        if size < 5 or at + size > len(body):
            return "its body is not git's fetch protocol"
        line = body[at + 4 : at + size].removesuffix(b"\n").decode("ascii", errors="replace")
        if _FETCH_LINE.fullmatch(line) is None:
            # Capabilities ride on a request's first want line only, once.
            if capabilities_named or _FIRST_WANT.fullmatch(line) is None:
                return "its body carries more than a git fetch asks for"
            capabilities_named = True
        named += line.startswith(_NAMED)
        if named > _MAX_NAMED:
            return "its body carries more than a git fetch asks for"
        at += size
    return None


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
    #: For a fetch, why its body (read before judging) is not one; None when it is.
    body_reason: str | None = "its body was not read"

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
    if is_fetch(head):
        return head.body_reason
    if head.method == "POST" and any(r.matches(head.host, head.target) for r in _KNOWN_READS):
        return None
    return "it sends data"
