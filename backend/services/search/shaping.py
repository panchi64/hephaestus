"""Shaping SearXNG's merged hit list into the batch the model reads.

SearXNG ranks hits from every engine into one list, where a single site often holds
several of the top slots and the same page recurs under tracking-parameter variants.
:func:`pick` keeps one hit per canonical URL and at most :data:`PER_HOST` per site ahead
of the rest, so a capped batch spans more sources. :func:`coverage` reads which engines
failed to answer, because a batch from a single engine is thinner than it looks.
"""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlsplit

from pydantic import JsonValue

from .dedupe import canonicalize_url

#: Hits one site may take before every other site's hits are placed.
PER_HOST = 2

type Hit = dict[str, JsonValue]

# An operator-configured provider can be any SearXNG, so its engine report is untrusted:
# only names of this shape and reasons from this list reach the model and the health row.
_ENGINE_NAME = re.compile(r"[a-z0-9][a-z0-9 ._-]{0,39}")
_REASONS = ("captcha", "access denied", "too many requests", "timeout", "http error")


def pick(results: list[JsonValue], limit: int) -> list[Hit]:
    """Up to ``limit`` hits in SearXNG's order, one per canonical URL, with a site's hits
    past :data:`PER_HOST` moved behind every other site's. A hit with no URL is kept: the
    model can still use its snippet."""
    seen: set[str] = set()
    per_host: Counter[str] = Counter()
    first: list[Hit] = []
    overflow: list[Hit] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        url = r.get("url")
        key = canonicalize_url(url) if isinstance(url, str) else ""
        if key:
            if key in seen:
                continue
            seen.add(key)
        host = urlsplit(key).netloc
        if host and per_host[host] >= PER_HOST:
            overflow.append(r)
            continue
        per_host[host] += 1
        first.append(r)
    return (first + overflow)[:limit]


def coverage(unresponsive: JsonValue, hits: list[Hit]) -> tuple[tuple[str, ...], str]:
    """The engines that didn't answer, and a note for the model when ``hits`` came from
    fewer than two engines because of them (``""`` otherwise). Some engine is refused on
    most queries, so a note on every failure would be noise the model learns to skip.
    ``unresponsive`` is SearXNG's ``unresponsive_engines``: ``[name, reason]`` pairs."""
    if not isinstance(unresponsive, list):
        return (), ""
    failures = [
        (name, _reason_word(reason))
        for pair in unresponsive
        if isinstance(pair, list) and len(pair) == 2
        for name, reason in [pair]
        if isinstance(name, str) and _ENGINE_NAME.fullmatch(name) and isinstance(reason, str)
    ]
    names = tuple(name for name, _ in failures)
    if not failures or len(_engines(hits)) >= 2:
        return names, ""
    listed = "; ".join(f"{name}: {reason}" for name, reason in failures)
    note = (
        f"Most search engines didn't answer this query ({listed}), so these results "
        + "come from one engine at most and may be thin."
    )
    return names, note


def _reason_word(reason: str) -> str:
    folded = reason.lower()
    return next((word for word in _REASONS if word in folded), "no answer")


def _engines(hits: list[Hit]) -> set[str]:
    return {
        engine
        for hit in hits
        if isinstance(engines := hit.get("engines"), list)
        for engine in engines
        if isinstance(engine, str)
    }
