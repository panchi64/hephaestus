"""In-memory, per-domain cookie jar — lets a solved JS/bot challenge carry forward.

Each fetch otherwise gets a fresh context with no cookies (deliberate isolation), so a
site that gates content behind a JS challenge (Reddit's ``js_challenge``, Cloudflare's
``cf_clearance``) re-issues and re-solves it on *every* fetch — slow, and repeated
challenges from one IP read as bot-like. This caches the cookies a context accumulates and
re-seeds the ones whose domain matches the next fetch's URL, so the clearance token
persists across fetches to the same site.

Deliberately **in-memory only** (never written to disk, never sealed — there is nothing to
leak at rest) and **bounded** (a TTL plus a hard cap on entries, oldest evicted first). It
relaxes the no-shared-cookies isolation only within a single process lifetime — the
tradeoff for not re-solving every challenge. Matching uses each cookie's own ``domain``
attribute (the site set it), so no public-suffix list is needed.
"""

from __future__ import annotations

import time
import urllib.parse
from collections.abc import Sequence
from typing import TYPE_CHECKING

from core.bounded import BoundedDict

if TYPE_CHECKING:
    # Playwright exports this shape only from its private package, so it is never imported
    # at runtime.
    from playwright._impl._api_structures import SetCookieParam
    from playwright.async_api import Cookie


def _host_matches(host: str, cookie_domain: str) -> bool:
    """Whether ``host`` is covered by a cookie scoped to ``cookie_domain`` — exact match or
    a subdomain (``www.reddit.com`` is covered by a ``.reddit.com`` cookie)."""
    d = cookie_domain.lstrip(".").lower()
    return bool(d) and (host == d or host.endswith("." + d))


def _key(cookie: SetCookieParam) -> tuple[str | None, str | None, str | None]:
    """The identity a later set overwrites: name within a (domain, path) scope."""
    return (cookie.get("name"), cookie.get("domain"), cookie.get("path"))


def _expired(cookie: SetCookieParam, now_wall: float) -> bool:
    expires = cookie.get("expires", -1)
    return isinstance(expires, (int, float)) and 0 < expires <= now_wall


class DomainCookieJar:
    """A bounded, TTL'd cache of Playwright cookie dicts, shared across fetches.

    ``ttl_s`` is how long a stored cookie survives in the cache regardless of its own
    expiry (a session cookie has none); ``max_entries`` caps total size. Both bound a
    long-running process — nothing here is persisted."""

    def __init__(self, *, ttl_s: float, max_entries: int) -> None:
        self._ttl_s: float = ttl_s
        # The float is when the cookie was stored, on the monotonic clock.
        self._entries: BoundedDict[
            tuple[str | None, str | None, str | None], tuple[SetCookieParam, float]
        ] = BoundedDict(max(1, max_entries))

    def seed_for(self, url: str) -> list[SetCookieParam]:
        """Cookies whose domain covers ``url``'s host — ready to hand to
        ``context.add_cookies``. ``_evict`` (run first) is the single owner of freshness, so
        what remains to do here is the host filter."""
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not host:
            return []
        self._evict()
        return [
            cookie
            for cookie, _ in self._entries.values()
            if _host_matches(host, str(cookie.get("domain", "")))
        ]

    def store(self, cookies: Sequence[Cookie]) -> None:
        """Merge a context's cookies into the cache (a later set overwrites an earlier one
        with the same name/domain/path). An already-expired cookie (the standard way a site
        *deletes* one) clears the entry it shadows and is not kept."""
        # Stale entries go first, so they never push a live one past the cap.
        self._evict()
        now_wall = time.time()
        now_mono = time.monotonic()
        merged: dict[tuple[str | None, str | None, str | None], SetCookieParam] = {}
        for raw in cookies:
            cookie: SetCookieParam = {**raw}
            merged[_key(cookie)] = cookie
        # Deletions go before additions, so a slot one frees is there for the other.
        live = {key: cookie for key, cookie in merged.items() if not _expired(cookie, now_wall)}
        for key in merged.keys() - live.keys():
            _ = self._entries.pop(key, None)
        for key, cookie in live.items():
            self._entries[key] = (cookie, now_mono)

    def _evict(self) -> None:
        """Drop entries past the cache TTL or their own expiry."""
        now_wall = time.time()
        now_mono = time.monotonic()
        for key, (cookie, stored) in list(self._entries.items()):
            if _expired(cookie, now_wall) or now_mono - stored > self._ttl_s:
                del self._entries[key]
