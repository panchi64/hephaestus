"""Shaping SearXNG's merged hit list into the batch the model reads.

SearXNG ranks hits from every engine into one list, where a single site often holds
several of the top slots and the same page recurs under ``www.`` and tracking-parameter
variants. :func:`pick` keeps one hit per page and at most :data:`PER_HOST` per site ahead
of the rest, so a capped batch spans more sources. :func:`coverage` reads which engines
failed to answer, because a batch from a single engine is thinner than it looks.
"""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlsplit, urlunsplit

from pydantic import JsonValue

from .dedupe import canonicalize_url

#: Hits one site may take before every other site's hits are placed.
PER_HOST = 2

type Hit = dict[str, JsonValue]

_TRACKING_PARAMS = frozenset({"fbclid", "gclid", "msclkid", "ref_src"})

# An operator-configured provider can be any SearXNG, so its engine report is untrusted.
# Names of this shape reach only the operator's health row; the model's note carries a
# count and words from _REASONS, nothing the provider wrote.
_ENGINE_NAME = re.compile(r"[a-z0-9][a-z0-9 ._-]{0,39}", re.IGNORECASE)
_REASONS = ("captcha", "access denied", "too many requests", "timeout", "http error")


def pick(results: list[JsonValue], limit: int) -> list[Hit]:
    """Up to ``limit`` hits in SearXNG's order, one per page, with a site's hits past
    :data:`PER_HOST` moved behind every other site's. A hit with no URL is kept: the
    model can still use its snippet."""
    seen: set[str] = set()
    per_host: Counter[str] = Counter()
    first: list[Hit] = []
    overflow: list[Hit] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        url = r.get("url")
        key = _hit_key(url) if isinstance(url, str) else ""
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


def coverage(unresponsive: JsonValue, results: list[JsonValue]) -> tuple[tuple[str, ...], str]:
    """The engines that didn't answer, and a note for the model when ``results`` came
    from fewer than two engines because of them (``""`` otherwise). Some engine is
    refused on most queries, so a note on every failure would be noise the model learns
    to skip. ``unresponsive`` is SearXNG's ``unresponsive_engines``: ``[name, reason]``
    pairs."""
    if not isinstance(unresponsive, list):
        return (), ""
    pairs = [
        (name, reason)
        for pair in unresponsive
        if isinstance(pair, list) and len(pair) == 2
        for name, reason in [pair]
        if isinstance(name, str) and isinstance(reason, str)
    ]
    names = tuple(name for name, _ in pairs if _ENGINE_NAME.fullmatch(name))
    if not pairs or len(_engines(results)) >= 2:
        return names, ""
    reasons = ", ".join(sorted({_reason_word(reason) for _, reason in pairs}))
    count = f"{len(pairs)} search engine" + (" didn't" if len(pairs) == 1 else "s didn't")
    note = (
        f"{count} answer this query ({reasons}), so these results come from one engine "
        + "at most and may be thin."
    )
    return names, note


def _hit_key(url: str) -> str:
    """:func:`canonicalize_url` folded further for search hits, where ``www.`` and
    tracking parameters (``utm_*``, click ids) mark the same page listed twice."""
    key = canonicalize_url(url)
    if not key:
        return ""
    parts = urlsplit(key)
    query = "&".join(p for p in parts.query.split("&") if p and not _is_tracking(p))
    return urlunsplit(("http", parts.netloc.removeprefix("www."), parts.path, query, ""))


def _is_tracking(param: str) -> bool:
    name = param.split("=", 1)[0].lower()
    return name.startswith("utm_") or name in _TRACKING_PARAMS


def _reason_word(reason: str) -> str:
    folded = reason.lower()
    return next((word for word in _REASONS if word in folded), "no answer")


def _engines(results: list[JsonValue]) -> set[str]:
    return {
        engine
        for r in results
        if isinstance(r, dict) and isinstance(engines := r.get("engines"), list)
        for engine in engines
        if isinstance(engine, str)
    }
