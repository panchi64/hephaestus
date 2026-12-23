"""Web tools — the agent's thin adapters over the web capabilities.

Two verbs reached through ``RunDeps``: ``search`` over
:class:`~services.search.SearchService` (SearXNG) and ``fetch`` over
:class:`~services.webfetch.BrowserFetcher` (render the page in a headless browser, extract
to Markdown). No logic here — it lives in the services. The results are typed dataclasses
Pydantic AI serializes for the model, already untrusted-wrapped by the service.

An unreadable URL, a blocked address and a missing capability (web not wired, or no
provider configured) raise a failure from ``tools/failures.py``: the model reads why and
picks another source, and since the same call would fail again it spends no retry budget.

**A repeat is a no-op, answered before it costs anything.** A thread that reads widely — a
research thread most of all — loops: it re-asks a search it already ran, or re-fetches a
page whose text is already sitting in its own context, and pays a full network round trip
and a second copy of the result for nothing. The run's :class:`~services.search.DedupeSets`
(``RunDeps.web_dedupe``) is *claimed* before the call and handed back if the call then
failed, and a ``run_code`` script's claims hold only for that script until it returns, so
a read the model never saw stays eligible while two parallel calls for the same thing
cannot both slip past the check.
The repeat returns a note saying where the answer is, because a bare "no results" would
read as "the web has nothing" and send the model looking again. It is a result rather than
a failure, so a script that repeats one read keeps its other results.

A search's key is its whole request — the query *and* the arguments that change what comes
back — so narrowing a question to the last day is a new read rather than a repeat of the
same words. Continuing a long page is the same idea for ``fetch``: ``offset > 0`` is the
documented way to page through a truncated result, so it is never deduped.
"""

from __future__ import annotations

from typing import Literal

from pydantic_ai import FunctionToolset, RunContext

from core.citations import STORED_RESULTS
from core.exceptions import DegradedCapabilityError, SSRFError, WebFetchError
from services.search import DedupeSets, SearchResults, SearchService
from services.webfetch import BrowserFetcher, FetchedPage

from .code_mode_marks import script_call_of
from .deps import RunDeps
from .failures import failed, refused, unavailable
from .provenance import require_seen

STORED_RESULTS.declare({"web_search": (SearchResults,), "web_fetch": (FetchedPage,)})

ALREADY_SEARCHED = (
    "Already searched that in this turn: its results are in your context, or went to the "
    "script that ran it. Ask a different question or read one of the results you have."
)

ALREADY_FETCHED = (
    "Already fetched {url} in this turn: its content is in your context, or went to the "
    "script that fetched it. Re-read it there, pass `offset` to continue past where it was "
    "truncated, or pick a different source."
)

# Module-level so the prompt corpus (`devkit/prompts.py`) audits its wording.
BLOCKED_HINT = "this address is blocked; do not try variants of it, use another source"


def _release(dedupe: DedupeSets, claim: str | None, script: str | None) -> None:
    """Hand a claimed key back after a read that didn't happen; a no-op without a claim."""
    if claim is not None:
        dedupe.release(claim, script=script)


def web_toolset() -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool
    async def search(
        ctx: RunContext[RunDeps],
        query: str,
        limit: int = 10,
        time_range: Literal["day", "week", "month", "year"] | None = None,
        category: Literal["web", "news", "code", "science"] = "web",
    ) -> SearchResults | str:
        """Searches the web and returns up to `limit` ranked results, each with a title,
        URL and snippet, and `published` when the engine knows the page's date.

        Use it for anything current, public or outside what you know for certain, and
        check rather than answer from memory when a fact may have changed. A question
        with several parts gets several searches, sent as parallel calls. For what the
        platform already holds (past conversations, memory, the operator's files), use
        `platform_search` instead.

        A snippet is the engine's excerpt, not the page: read a result with `web_fetch`
        before you rely on it or cite it. No results means the search ran and found
        nothing; conclude from that rather than retrying the same query. Repeating a
        search already run in this turn returns nothing new, so ask a different question
        or read a result you have.

        Args:
            query: What to search for, phrased as you would type it into a search
                engine.
            limit: The most results to return. Default 10.
            time_range: Restrict results to pages from the last day, week, month or
                year, for a question about recent events.
            category: Which engines answer. `web` is general search; `news` searches
                news sites; `code` searches GitHub, Stack Overflow, documentation and
                package registries; `science` searches papers (arXiv, PubMed, Semantic
                Scholar).
        """
        svc = ctx.deps.caps.get_optional(SearchService)
        if svc is None:
            raise unavailable("web search is unavailable")
        dedupe, script = ctx.deps.web_dedupe, script_call_of(ctx)
        claim = dedupe.claim_search(
            query, limit=limit, time_range=time_range, category=category, script=script
        )
        if claim is None:
            # The query isn't repeated: this result is a source of seen addresses, and the
            # query is the model's own text.
            return ALREADY_SEARCHED
        try:
            results = await svc.search(
                ctx.deps.owner_id, query, limit=limit, time_range=time_range, category=category
            )
        except DegradedCapabilityError as exc:
            dedupe.release(claim, script=script)
            raise unavailable("web search is unavailable", cause=str(exc)) from exc
        except BaseException:
            # Anything else — including the turn being cancelled mid-call — means this
            # search never produced results either, so it must stay askable.
            dedupe.release(claim, script=script)
            raise
        return results

    @toolset.tool
    async def fetch(
        ctx: RunContext[RunDeps], url: str, offset: int = 0, goal: str | None = None
    ) -> FetchedPage | str:
        """Fetches one web page, renders it, and returns its main content as Markdown.

        Use it to read a `web_search` result in full, a URL the operator gave you, or a
        link on a page you already read. Any other address stops for the operator's
        approval, which then covers its host for this conversation. To click, fill a
        form, sign in or read a page that only appears after interaction, use the
        `browse` tools.

        A long page comes back up to a fixed budget, ending in a truncation notice; call
        again with the same `url` and the `offset` the notice gives to read on. A page
        that renders dynamically may shift slightly between those calls. Fetching a URL
        already read in this turn returns nothing new, so look back at it in your
        context. When a URL cannot be read you are told why; a guessed variation of
        the same address is rarely readable either, so the next step is another source.

        Args:
            url: The full URL, including `https://`.
            offset: Where to resume a truncated page, as its truncation notice gives it.
            goal: What you are looking for on the page. On a large page the result is
                then distilled to what is relevant to it. Omit it, or page with
                `offset`, to read the raw text.
        """
        svc = ctx.deps.caps.get_optional(BrowserFetcher)
        if svc is None:
            raise unavailable(
                "web fetch is unavailable in this deployment",
                hints=["answer from search results and what you know, and say so"],
            )
        await require_seen(ctx, url)
        dedupe, script = ctx.deps.web_dedupe, script_call_of(ctx)
        # `offset` is how a truncated page is continued, so a paging call is a different
        # read of the same URL rather than a repeat of one — and takes no key at all.
        first_read = offset == 0
        claim = dedupe.claim_url(url, script=script) if first_read else None
        if first_read and claim is None:
            return ALREADY_FETCHED.format(url=url)
        try:
            page = await svc.fetch(ctx.deps.owner_id, url, offset=offset, goal=goal)
        except SSRFError as exc:
            # A refused target is a hard boundary, not a "try again" — tell the model
            # plainly so it moves on instead of probing variants of a blocked address.
            _release(dedupe, claim, script)
            raise refused(
                f"refused to fetch {url}",
                cause=str(exc),
                hints=[BLOCKED_HINT],
            ) from exc
        except WebFetchError as exc:
            # Terminal for this URL: the same fetch would fail again, so the model is told
            # to move on rather than asked to retry.
            _release(dedupe, claim, script)
            raise failed(
                f"could not read {url}",
                cause=str(exc),
                hints=[exc.hint or "pick a different source"],
            ) from exc
        except BaseException:
            _release(dedupe, claim, script)
            raise
        return page

    return toolset
