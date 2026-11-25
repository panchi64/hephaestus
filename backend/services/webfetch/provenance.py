"""Which web addresses a conversation may open without asking.

A URL is free once the conversation has *seen* it: the operator wrote it, a web search
returned it, or a page the agent read showed it. Anything else is an address the model
composed, and a composed address is how read data leaves: `https://host/?q=<what it
read>`. So the comparison is verbatim (after spelling normalization), and a bare origin
is free only for a host already seen or on the egress allowlist. The operator's approval
of one address covers its host for the rest of the conversation.

Tool results are read off the run's own messages each time (``tools/provenance.py``),
so they survive a restart; the operator's words are recorded as they enter a turn
(``agent/turn.py``), because a user message is also the shape every injected notice and
sub-agent report takes. Both are kept per scratch key, which a spawned agent shares with
the thread that spawned it.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit, urlunsplit

from services.egress import domain_covers

#: An absolute web address in running text, JSON or Markdown.
_URL = re.compile(r"https?://[^\s<>\"'`\\]+", re.IGNORECASE)
#: A Markdown link target, absolute or relative to the page it sits on.
_LINK = re.compile(r"\]\(([^)\s]+)")
_TRAILING = ".,;:!?*_~"
#: Conversations whose sets are held; the least recently used one is dropped past this.
_MAX_CONVERSATIONS = 512


def normalize(url: str) -> str | None:
    """One spelling per address: scheme folded to https, host lowercased, default port and
    a trailing slash dropped. ``None`` for anything that is no web URL.

    Userinfo and the fragment are kept, so they have to match a seen address exactly: the
    first is sent as credentials and the second is readable by the page's scripts, so
    either could carry data appended to an address that was otherwise seen.
    """
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").rstrip(".")
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    userinfo = parts.netloc.rpartition("@")[0]
    if userinfo:
        netloc = f"{userinfo}@{netloc}"
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    return urlunsplit(("https", netloc, path, parts.query, parts.fragment))


def host_of(url: str) -> str | None:
    try:
        host = urlsplit(url.strip()).hostname
    except ValueError:
        return None
    return host.rstrip(".") if host else None


def is_bare_origin(url: str) -> bool:
    """A site's front door: no path beyond `/`, no query, fragment or userinfo, so it
    carries nothing."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    return (
        parts.path in ("", "/")
        and not parts.query
        and not parts.fragment
        and "@" not in parts.netloc
    )


def urls_in(text: str, *, base: str | None = None) -> Iterable[str]:
    """Every address ``text`` shows, with Markdown links resolved against ``base``."""
    for match in _URL.finditer(text):
        yield _trim(match.group(0))
    if base is not None:
        for match in _LINK.finditer(text):
            target = match.group(1)
            if not target.startswith(("http://", "https://", "#", "mailto:")):
                yield urljoin(base, target)


def keep_page_links(text: str, page: str, base: str, *, mark: str) -> str:
    """``text`` with every address the ``page`` doesn't show replaced by ``mark``: what is
    said about a page counts as seen only where the page itself says it."""
    on_page = {n for url in urls_in(page, base=base) if (n := normalize(url)) is not None}

    def foreign(url: str) -> bool:
        return normalize(url) not in on_page

    def absolute(match: re.Match[str]) -> str:
        url = _trim(match.group(0))
        return mark + match.group(0)[len(url) :] if foreign(url) else match.group(0)

    def linked(match: re.Match[str]) -> str:
        target = match.group(1)
        if target.startswith(("#", "mailto:")) or not foreign(urljoin(base, target)):
            return match.group(0)
        return f"]({mark}"

    return _LINK.sub(linked, _URL.sub(absolute, text))


_OPENER = {")": "(", "]": "["}


def _trim(url: str) -> str:
    """Drop the sentence punctuation and the unbalanced closing bracket that text wraps a
    URL in, keeping a bracket the URL itself opened (`/wiki/Foo_(bar)`)."""
    url = url.rstrip(_TRAILING)
    while url[-1:] in _OPENER and url.count(url[-1]) > url.count(_OPENER[url[-1]]):
        url = url[:-1].rstrip(_TRAILING)
    return url


@dataclass
class _Seen:
    urls: set[str] = field(default_factory=set[str])
    hosts: set[str] = field(default_factory=set[str])
    granted: set[str] = field(default_factory=set[str])


class UrlProvenance:
    """The seen-sets, held in memory per scratch key."""

    def __init__(self, max_conversations: int = _MAX_CONVERSATIONS) -> None:
        self._sets: OrderedDict[str, _Seen] = OrderedDict()
        self._max: int = max_conversations

    def observe(self, key: str, text: str, *, base: str | None = None) -> None:
        """Record every address ``text`` shows as seen in ``key``'s conversation."""
        seen = self._set(key)
        for url in urls_in(text, base=base):
            if (normal := normalize(url)) is not None:
                seen.urls.add(normal)
                if (host := host_of(normal)) is not None:
                    seen.hosts.add(host)

    def grant(self, key: str, url: str) -> None:
        """The operator approved opening ``url``; its host is free from now on."""
        if (host := host_of(url)) is not None:
            self._set(key).granted.add(host)

    def unseen_reason(self, key: str, url: str, allowlist: Iterable[str]) -> str | None:
        """Why opening ``url`` needs the operator, or ``None`` when it is free."""
        normal = normalize(url)
        host = host_of(url)
        if normal is None or host is None:
            return None
        seen = self._set(key)
        if normal in seen.urls or host in seen.granted:
            return None
        if is_bare_origin(url) and (host in seen.hosts or domain_covers(host, allowlist)):
            return None
        return (
            f"it opens {url}, an address no operator message, search result or page in this "
            + "conversation showed"
        )

    def forget(self, key: str) -> None:
        _ = self._sets.pop(key, None)

    def _set(self, key: str) -> _Seen:
        seen = self._sets.get(key)
        if seen is None:
            seen = self._sets[key] = _Seen()
            while len(self._sets) > self._max:
                _ = self._sets.popitem(last=False)
        else:
            self._sets.move_to_end(key)
        return seen
