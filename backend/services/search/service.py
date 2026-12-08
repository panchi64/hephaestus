"""Web search over a SearXNG instance — the agent's window onto the open web.

By default the backend's own managed instance (`services.searxng`), needing no operator
setup; an enabled provider in the DB-backed registry overrides it (a custom/remote
instance). **search** queries the active instance's JSON API and returns the hits (title,
url, snippet) as a :class:`SearchResults` batch: the untrusted-content preamble ships once
(:func:`core.untrusted.untrusted_preamble`) and each snippet is a bare fence sharing that
call's one nonce (:func:`core.untrusted.untrusted_fence`) — web content is data, never
instructions, but the "treat as data" instruction needn't repeat per result. The provider
catalog is owner-scoped and managed like the model registry (encrypted key seam,
``in_session`` writes). The service raises domain errors only; the tool/route layers map
them to retries or HTTP, keeping it reusable by non-agent callers.

Fetching a page's *content* is a separate capability — :mod:`services.webfetch` renders
the page in a headless browser and extracts it to Markdown.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast

import httpx2
from pydantic import JsonValue
from sqlalchemy import Engine
from sqlmodel import Session, select

from core.citations import Citation
from core.db import get_owned, in_session
from core.exceptions import DegradedCapabilityError
from core.net import borrowed_client
from core.serde import parse_json
from core.throttle import DomainThrottle
from core.untrusted import unfence, untrusted_fence, untrusted_preamble
from core.vault import Vault
from models.search import SearchProvider

from .shaping import coverage, pick

type _QueryValue = str | int | float | bool | None

type SearchCategory = Literal["web", "news", "code", "science"]

_SEARXNG_CATEGORY: dict[SearchCategory, str] = {
    "web": "general",
    "news": "news",
    "code": "it",
    "science": "science",
}


def _text(value: JsonValue) -> str:
    return value if isinstance(value, str) else ""


@dataclass(frozen=True)
class SearchResult:
    """One web search hit. ``title`` and ``snippet`` are untrusted-wrapped (the provider
    relays what arbitrary pages wrote); ``url`` is the address the hit is at.
    ``published`` is the raw publication date the engine reported (``publishedDate``),
    when it knew one — a bare string, useful for judging freshness."""

    title: str
    url: str
    snippet: str
    published: str | None = None


@dataclass(frozen=True)
class SearchResults:
    """A whole search call's results. ``instruction`` is the single untrusted-content
    preamble for the batch (``""`` when there were no hits); each result's ``snippet`` is
    a bare fence sharing that call's one nonce — so a batch of N results carries the
    "treat as data" instruction once, not once per snippet. ``note`` names the engines
    that didn't answer when that left the results to one engine at most, else ``""``."""

    instruction: str
    results: list[SearchResult]
    note: str = ""

    def citations(self) -> list[Citation]:
        """The hits, in result order — how the run stream learns a search's sources
        without the event translator having to know what a search result is. Already
        URL-unique from :func:`~services.search.shaping.pick`, so nothing is deduped here.

        ``listed`` and not a stronger claim: a search hit is a title, a URL and whatever
        the engine chose to show of the page. The page itself was not opened, and a row
        that said otherwise would make "cited" mean no more than "an engine returned it".
        A `web_fetch` of one of these emits it again at ``read``.

        The snippet is **unfenced** here. The fence is how the text is handed to the
        model; the citation is how it is handed to the operator, and a row opening on
        ``<untrusted id="…">`` is tag noise in front of the sentence they
        wanted. Nothing is more trusted for the unwrap — it never leaves this row.

        **A hit with no URL is dropped rather than cited.** ``pick`` keeps such hits for
        the model, which can still use the snippet. A citation cannot survive the same
        way: it is a row the operator
        clicks, :class:`~core.citations.Citation` refuses a web source without an address,
        and letting one through would raise here — inside the translator's citation pass,
        taking every *other* source in the same search down with it.
        """
        return [
            Citation(
                url=item.url,
                title=unfence(item.title),
                snippet=unfence(item.snippet),
                published=item.published,
                engagement="listed",
            )
            for item in self.results
            if item.url
        ]


@dataclass(frozen=True)
class _SearchTarget:
    """The resolved instance to query — either an operator-configured provider or
    the backend's managed SearXNG. ``api_key`` is already decrypted."""

    base_url: str
    engines: list[str]
    params: dict[str, object]
    api_key: str | None


class SearchService:
    """SearXNG-backed web search + the owner-scoped provider catalog.

    ``http_client`` is the pooled outbound client (``follow_redirects=False`` — an
    unguarded redirect off the JSON API would be an SSRF hole, so search refuses to follow
    one); None ⇒ a transient client per call (the path tests take). ``managed_url`` returns
    the backend's self-managed SearXNG URL (or ``None`` until it is ready) — the zero-config
    default used when the operator has configured no provider of their own.
    ``min_interval_s`` queues queries to one instance with that gap between them.
    """

    def __init__(
        self,
        engine: Engine,
        vault: Vault,
        *,
        http_client: httpx2.AsyncClient | None = None,
        managed_url: Callable[[], str | None] | None = None,
        timeout_s: float = 15.0,
        result_limit: int = 10,
        min_interval_s: float = 0.0,
    ) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault
        self._http_client: httpx2.AsyncClient | None = http_client
        self._managed_url: Callable[[], str | None] | None = managed_url
        self._timeout_s: float = timeout_s
        self._result_limit: int = result_limit
        self._throttle: DomainThrottle = DomainThrottle(min_interval_s=min_interval_s)
        self._engine_trouble: tuple[str, ...] = ()

    @property
    def engine(self) -> Engine:
        return self._engine

    @property
    def engine_trouble(self) -> tuple[str, ...]:
        """The engines that didn't answer the latest search, for the health row. Cleared
        by a failed search and by any provider change, which can switch the instance."""
        return self._engine_trouble

    @property
    def vault(self) -> Vault:
        """The vault that seals provider keys."""
        return self._vault

    # --- provider catalog -------------------------------------------------

    async def list_providers(self, owner_id: str) -> list[SearchProvider]:
        def work(session: Session) -> list[SearchProvider]:
            return list(
                session.exec(
                    select(SearchProvider)
                    .where(SearchProvider.owner_id == owner_id)
                    .order_by(SearchProvider.name)
                ).all()
            )

        return await in_session(self._engine, work)

    async def get_provider(self, owner_id: str, provider_id: str) -> SearchProvider:
        return await get_owned(
            self._engine, SearchProvider, provider_id, owner_id, what="search provider"
        )

    async def create_provider(
        self,
        owner_id: str,
        *,
        name: str,
        base_url: str,
        enabled: bool = True,
        engines: list[str] | None = None,
        params: dict[str, object] | None = None,
        api_key: str | None = None,
    ) -> SearchProvider:
        provider = SearchProvider(
            owner_id=owner_id,
            name=name,
            base_url=base_url,
            enabled=enabled,
            engines=engines or [],
            params=params or {},
            api_key_enc=self._vault.encrypt_str(api_key) if api_key else None,
        )

        def work(session: Session) -> SearchProvider:
            session.add(provider)
            session.flush()
            session.refresh(provider)
            return provider

        self._engine_trouble = ()
        return await in_session(self._engine, work)

    async def update_provider(
        self, owner_id: str, provider_id: str, **changes: object
    ) -> SearchProvider:
        """Apply field changes. ``api_key`` (plaintext, or "" to clear) is sealed
        before storage; every other key maps straight onto the column."""
        _ = await self.get_provider(owner_id, provider_id)  # ownership check

        def work(session: Session) -> SearchProvider:
            provider = session.get(SearchProvider, provider_id)
            assert provider is not None  # just confirmed it exists and is owned
            for key, value in changes.items():
                if key == "api_key":
                    provider.api_key_enc = self._vault.encrypt_str(str(value)) if value else None
                elif value is not None:
                    setattr(provider, key, value)
            provider.updated_at = datetime.now(UTC)
            session.add(provider)
            session.flush()
            session.refresh(provider)
            return provider

        self._engine_trouble = ()
        return await in_session(self._engine, work)

    async def delete_provider(self, owner_id: str, provider_id: str) -> None:
        _ = await self.get_provider(owner_id, provider_id)  # ownership check

        def work(session: Session) -> None:
            provider = session.get(SearchProvider, provider_id)
            if provider is not None:
                session.delete(provider)

        self._engine_trouble = ()
        await in_session(self._engine, work)

    async def _resolve_target(self, owner_id: str) -> _SearchTarget:
        """The instance to query: the first enabled operator-configured provider
        (an override), else the backend's managed SearXNG, else a degraded
        capability (no web search)."""
        providers = await self.list_providers(owner_id)
        active = next((p for p in providers if p.enabled), None)
        if active is not None:
            return _SearchTarget(
                base_url=active.base_url,
                engines=active.engines,
                params=active.params,
                api_key=self._vault.decrypt_str(active.api_key_enc) if active.api_key_enc else None,
            )
        managed = self._managed_url() if self._managed_url is not None else None
        if managed:
            return _SearchTarget(base_url=managed, engines=[], params={}, api_key=None)
        raise DegradedCapabilityError("no web search provider configured")

    # --- search -----------------------------------------------------------

    async def search(
        self,
        owner_id: str,
        query: str,
        *,
        limit: int | None = None,
        time_range: str | None = None,
        category: SearchCategory = "web",
    ) -> SearchResults:
        """Query the active SearXNG provider's JSON API. An empty result list is a
        valid answer (the model concludes, rather than looping); an unreachable
        provider or non-JSON response is a degraded capability. ``time_range``, when one
        of ``day``/``week``/``month``/``year``, restricts results to recent pages (any
        other value is ignored). ``category`` picks the SearXNG category queried, unless
        the provider names its own engines: SearXNG adds a category's engines to an
        engine list rather than narrowing it. The configured timeout bounds the wait in
        the instance's queue and the request, each."""
        target = await self._resolve_target(owner_id)
        limit = max(1, self._result_limit if limit is None else limit)
        params: dict[str, object] = {"q": query, "format": "json"}
        if target.engines:
            params["engines"] = ",".join(target.engines)
        else:
            params["categories"] = _SEARXNG_CATEGORY[category]
        params.update(target.params)
        if time_range in ("day", "week", "month", "year"):
            params["time_range"] = time_range
        headers: dict[str, str] = {}
        if target.api_key:
            headers["Authorization"] = f"Bearer {target.api_key}"
        url = target.base_url.rstrip("/") + "/search"

        self._engine_trouble = ()
        try:
            async with (
                self._throttle.slot(url, wait_s=self._timeout_s),
                borrowed_client(self._http_client) as client,
            ):
                # No redirect-following: the provider answers /search?format=json
                # directly, and an unguarded redirect would be an SSRF hole — so refuse it.
                resp = await client.get(
                    url,
                    params=cast("dict[str, _QueryValue]", params),
                    headers=headers,
                    timeout=self._timeout_s,
                    follow_redirects=False,
                )
        except httpx2.HTTPError as exc:
            raise DegradedCapabilityError(f"search provider unreachable: {exc}") from exc
        except TimeoutError as exc:
            raise DegradedCapabilityError(
                "web search is busy with earlier queries; try again shortly"
            ) from exc
        if resp.status_code >= 400 or resp.is_redirect:
            raise DegradedCapabilityError(f"search provider returned HTTP {resp.status_code}")
        try:
            data = parse_json(resp.content)
        except ValueError as exc:
            raise DegradedCapabilityError(
                "search provider did not return JSON (enable SearXNG's json format)"
            ) from exc
        if not isinstance(data, dict):
            raise DegradedCapabilityError("search provider returned an unexpected JSON shape")

        results = data.get("results") or []
        if not isinstance(results, list):
            raise DegradedCapabilityError("search provider returned an unexpected JSON shape")
        # One nonce for the whole call: the preamble ships once and every snippet is a bare
        # fence sharing it, so a batch of N results doesn't repeat the "treat as data"
        # instruction N times.
        nonce = secrets.token_hex(8)
        hits = pick(results, limit)
        out: list[SearchResult] = []
        for r in hits:
            hit_url = _text(r.get("url"))
            out.append(
                SearchResult(
                    # The page wrote its title too, so it is fenced like the snippet.
                    title=untrusted_fence(_text(r.get("title")), nonce, source=hit_url),
                    url=hit_url,
                    snippet=untrusted_fence(_text(r.get("content")), nonce, source=hit_url),
                    published=_text(r.get("publishedDate")) or None,
                )
            )
        self._engine_trouble, note = coverage(data.get("unresponsive_engines"), results)
        instruction = untrusted_preamble(nonce) if out else ""
        return SearchResults(instruction=instruction, results=out, note=note)
