"""Platform search — the agent's one way to reach anything outside its own conversation.

A conversation's context holds only that conversation. Everything else the platform has
accumulated (other conversations, memory, indexed files and uploads, thread work
summaries, sub-agent reports, whatever a feature indexes, and the skill and agent
catalogs) is searched here on demand instead of being injected, so the brief does not
grow with the platform's history.

``platform_search`` fans out over the corpus sources and the catalogs and fuses them by
rank. Each hit carries a ``ref``; ``platform_read`` opens one in full. Searching sources
that hold other people's words is global recall and pauses for approval (AE-3.8); memory
and the catalogs hold only what the operator kept or approved, so a search confined to
them does not.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import cast

from pydantic_ai import FunctionToolset, ModelRetry, RunContext
from pydantic_ai.tools import ToolDefinition

from core.citations import STORED_RESULTS, Citation
from core.declarations import DeclaredTable
from core.diagnostics import render_tool_error, suggest
from core.untrusted import new_nonce, unfence, untrusted_fence, untrusted_preamble
from services import ranking
from services.corpus import CorpusHit, CorpusIndex
from services.plugins import PluginStore
from services.private_area import PrivateArea
from services.projects import visible_project_ids
from services.recall_index import rank_texts

from .corpus import CorpusPassages, retrieve_in_files
from .deps import RunDeps
from .failures import failed, unavailable
from .project_agents import run_catalog
from .recall_gate import (
    CONVERSATIONS_SURFACE,
    gate_global_recall,
    gate_private_read,
    own_private_files,
)
from .skills import skill_catalog


@dataclass(frozen=True)
class PlatformSource:
    """A corpus-backed source ``platform_search`` can be pointed at by name."""

    #: The corpus source kinds searched for it.
    corpus_kinds: tuple[str, ...]
    #: The corpus surface whose hits are reported as this source; ``None`` for one made of
    #: indexed folders and uploads.
    surface_id: str | None = None


#: Source name → what it searches. A feature indexing its own records into the corpus
#: declares its source on its manifest (``FeatureManifest.platform_sources``).
PLATFORM_SOURCES: DeclaredTable[str, PlatformSource] = DeclaredTable(
    "platform sources",
    {
        "conversations": PlatformSource(("conversations",), CONVERSATIONS_SURFACE),
        "memory": PlatformSource(("memory",), "surf-memory"),
        "files": PlatformSource(("folder", "uploads")),
        "summaries": PlatformSource(("summaries",), "surf-summaries"),
        "reports": PlatformSource(("reports",), "surf-reports"),
    },
)
#: Surfaces keyed by conversation id, which never return the caller's own thread.
_THREAD_SURFACES = frozenset({CONVERSATIONS_SURFACE, "surf-summaries"})
_LOCKED_TITLE = "Locked chat"
_LOCKED_EXCERPT = "Hidden. Open it with platform_read and a purpose; the operator is asked first."
#: Sources answered from a catalog of what the operator published, not from the corpus.
_CATALOGS: frozenset[str] = frozenset({"skills", "agents", "plugins"})
_UNGATED: frozenset[str] = frozenset({"memory"}) | _CATALOGS


def all_sources() -> tuple[str, ...]:
    return (*PLATFORM_SOURCES, *sorted(_CATALOGS))


#: Characters of one item ``platform_read`` returns before cutting it short.
READ_LIMIT = 40_000


@dataclass(frozen=True)
class PlatformHit:
    ref: str
    source: str
    title: str
    #: The excerpt, inside this batch's untrusted fence (catalog entries are not fenced).
    excerpt: str
    at: str | None
    matched_by: str


@dataclass(frozen=True)
class PlatformResults:
    instruction: str
    hits: list[PlatformHit]

    def citations(self) -> list[Citation]:
        return [
            Citation(
                kind="corpus",
                title=hit.title,
                source_id=hit.ref.partition(":")[0],
                ref=hit.ref.partition(":")[2],
                snippet=unfence(hit.excerpt),
                engagement="listed",
            )
            for hit in self.hits
            if hit.source not in _CATALOGS
        ]


@dataclass(frozen=True)
class PlatformDocument:
    ref: str
    title: str
    instruction: str
    text: str
    at: str | None = None

    def citations(self) -> list[Citation]:
        if self.ref.startswith(("skill:", "agent:", "plugin:")):
            return []
        source_id, _, ref = self.ref.partition(":")
        return [
            Citation(
                kind="corpus",
                title=self.title,
                source_id=source_id,
                ref=ref,
                snippet=unfence(self.text),
                engagement="read",
            )
        ]


STORED_RESULTS.declare(
    {
        "platform_search": (PlatformResults, CorpusPassages),
        "platform_read": (PlatformDocument,),
    }
)


def _since(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ModelRetry(
            render_tool_error(
                f"`since` is not an ISO date: {value!r}",
                hints=["pass a date such as `2026-03-01`, or a datetime"],
            )
        ) from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _stamp(at: datetime | None) -> str | None:
    return at.isoformat(timespec="minutes") if at is not None else None


def _platform_hit(hit: CorpusHit, nonce: str) -> PlatformHit:
    """A corpus hit as the model sees it; a private thread only as a placeholder."""
    if hit.private:
        return PlatformHit(
            ref=hit.gid,
            source=_source_of(hit),
            title=_LOCKED_TITLE,
            excerpt=_LOCKED_EXCERPT,
            at=_stamp(hit.at),
            matched_by=hit.matched_by,
        )
    return PlatformHit(
        ref=hit.gid,
        source=_source_of(hit),
        title=hit.title or hit.ref,
        excerpt=untrusted_fence(hit.text, nonce, source=hit.gid),
        at=_stamp(hit.at),
        matched_by=hit.matched_by,
    )


def _source_of(hit: CorpusHit) -> str:
    return next(
        (name for name in PLATFORM_SOURCES if PLATFORM_SOURCES[name].surface_id == hit.source_id),
        "files",
    )


async def _enumerate_sources(_ctx: RunContext[RunDeps], tool_def: ToolDefinition) -> ToolDefinition:
    """Name every source in the schema; the set is declared by features, so it can't be a
    ``Literal`` in the signature."""
    schema = dict(tool_def.parameters_json_schema)
    properties = dict(cast(dict[str, object], schema.get("properties", {})))
    properties["sources"] = {
        "anyOf": [
            {"type": "array", "items": {"type": "string", "enum": list(all_sources())}},
            {"type": "null"},
        ],
        "default": None,
    }
    schema["properties"] = properties
    return replace(tool_def, parameters_json_schema=schema)


def platform_toolset() -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool(prepare=_enumerate_sources)
    async def search(
        ctx: RunContext[RunDeps],
        query: str,
        sources: list[str] | None = None,
        since: str | None = None,
        limit: int = 8,
        files: list[str] | None = None,
    ) -> PlatformResults | CorpusPassages:
        """Searches everything the platform holds outside this conversation: other
        conversations, memory, the operator's indexed files and uploads, work summaries,
        sub-agent reports, what features such as routines index, and the catalogs of
        skills, agents and plugins. Your context holds only this conversation, so this is
        how you reach the rest. With `files`, it searches inside those files only, such as
        a long document attached to this conversation, and returns the matching passages.

        Use `web_search` for the public web instead, and `files_grep` for files in a
        project.

        Returns up to `limit` hits ranked across sources, each with a `ref`, its
        `source`, a title, an excerpt and a date. The excerpt is a fragment: open a hit
        with `platform_read` before you rely on it or quote it. No hits means nothing
        matched; conclude from that rather than rephrasing the same search.

        A search confined to `memory` and the catalogs runs at once. Any other source
        holds content the operator did not write, so the search pauses for their
        approval first; name only the `sources` you need.

        A hit titled `Locked chat` is a private conversation that matched; its title and
        text are withheld. Open it with `platform_read` only if you need it.

        Args:
            query: What you are looking for, in plain words. It matches by meaning and by
                keyword.
            sources: Which sources to search. Omit to search all of them.
            since: An ISO date (`2026-03-01`) or datetime; only items from then on are
                returned. The catalogs carry no dates, so they are skipped when this is
                set.
            limit: The most hits to return. Default 8.
            files: Upload ids, as attachment notes give them, to search inside instead of
                the sources. A file kept out of the knowledge base is still searched by id.
        """
        if files:
            return await retrieve_in_files(ctx, query, files, limit)
        known = all_sources()
        chosen = tuple(dict.fromkeys(sources or known))
        unknown = [source for source in chosen if source not in known]
        if unknown:
            raise ModelRetry(
                render_tool_error(
                    f"unknown source(s): {', '.join(unknown)}",
                    hints=[f"choose from {', '.join(known)}"],
                )
            )
        after = _since(since)
        if not set(chosen) <= _UNGATED:
            gate_global_recall(ctx)
        deps = ctx.deps
        lists: list[list[PlatformHit]] = []
        nonce = new_nonce()

        kinds = [
            kind
            for source in chosen
            if (spec := PLATFORM_SOURCES.get(source)) is not None
            for kind in spec.corpus_kinds
        ]
        index = deps.caps.get_optional(CorpusIndex)
        if kinds and index is None and not _CATALOGS & set(chosen):
            raise unavailable("platform search is unavailable")
        if kinds and index is not None:
            area = deps.caps.get_optional(PrivateArea)
            hits = await index.retrieve(
                deps.owner_id,
                query,
                sources=kinds,
                limit=limit + 1,
                visible_projects=visible_project_ids(deps.project_id),
                since=after,
                include_private=area is not None and area.is_unlocked(),
            )
            lists.append(
                [
                    _platform_hit(hit, nonce)
                    for hit in hits
                    if not (hit.source_id in _THREAD_SURFACES and hit.ref == deps.conversation_id)
                ]
            )
        tokens = ranking.tokens(query)
        if "skills" in chosen and after is None:
            lists.append(await _skill_hits(ctx, tokens))
        if "agents" in chosen and after is None:
            lists.append(await _agent_hits(ctx, tokens))
        if "plugins" in chosen and after is None:
            lists.append(await _plugin_hits(ctx, tokens))

        by_ref = {hit.ref: hit for hits in lists for hit in hits}
        fused = ranking.rrf_lists([[hit.ref for hit in hits] for hits in lists])
        ranked = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[:limit]
        found = [by_ref[ref] for ref, _ in ranked]
        fenced = any(hit.source not in _CATALOGS for hit in found)
        return PlatformResults(instruction=untrusted_preamble(nonce) if fenced else "", hits=found)

    @toolset.tool
    async def read(
        ctx: RunContext[RunDeps], ref: str, purpose: str | None = None
    ) -> PlatformDocument | str:
        """Opens one `platform_search` hit in full by its `ref`: a past conversation, a
        memory, a file, a summary, a report or a routine's output, cut off after
        40,000 characters.

        A skill or plugin hit is not opened here; the result tells you which tool loads
        it. An agent hit returns the agent's description and instructions.

        A `Locked chat` hit is a private conversation. Opening one needs `purpose`, and the
        operator approves every read. A decline is their decision about that conversation,
        so it stays closed to you by any route.

        Args:
            ref: The `ref` exactly as the search hit gave it.
            purpose: Required for a `Locked chat`: one sentence on what you need from it and
                why. The operator reads it when deciding.
        """
        deps = ctx.deps
        include_private = await gate_private_read(ctx, ref, purpose)
        kind, _, name = ref.partition(":")
        if kind == "skill":
            return (
                f"`{name}` is a skill. Call `load_capability` with that name to load its "
                "instructions."
            )
        if kind == "plugin":
            return (
                f"`{name}` is a plugin. Load its tools with `search_tools` for the `plugins` "
                f"group; they are named `plugins_{name}_<tool>`."
            )
        if kind == "agent":
            catalog = await run_catalog(ctx)
            agent = catalog.get(name)
            if agent is None:
                near = suggest(name, catalog)
                raise ModelRetry(
                    render_tool_error(
                        f"no agent named {name!r}",
                        hints=[near] if near else ["use a `ref` from a `platform_search` hit"],
                    )
                )
            return PlatformDocument(
                ref=ref,
                title=agent.name,
                instruction="",
                text=f"{agent.description}\n\n{agent.instructions}".strip(),
            )
        if not kind or not name:
            raise ModelRetry(
                render_tool_error(
                    f"{ref!r} is not a ref",
                    hints=["use a `ref` exactly as a `platform_search` hit gave it"],
                )
            )
        index = deps.caps.get_optional(CorpusIndex)
        if index is None:
            raise unavailable("platform search is unavailable")
        document = await index.read(
            deps.owner_id,
            ref,
            visible_projects=visible_project_ids(deps.project_id),
            include_private=include_private,
            allowed_private=await own_private_files(ctx),
        )
        if document is None:
            # Private, out-of-scope and deleted items read as missing too, which no change
            # to the ref fixes.
            raise failed(
                f"nothing could be opened for ref {ref!r}",
                cause=(
                    "the ref is mistyped, the item was deleted, or it is private or outside "
                    + "this conversation's project"
                ),
                hints=["check the `ref` against the `platform_search` hit it came from"],
            )
        text = document.text
        if len(text) > READ_LIMIT:
            text = (
                f"{text[:READ_LIMIT]}\n\n[Cut at {READ_LIMIT} characters; "
                f"{len(text) - READ_LIMIT} more not shown.]"
            )
        nonce = new_nonce()
        return PlatformDocument(
            ref=ref,
            title=document.title,
            instruction=untrusted_preamble(nonce),
            text=untrusted_fence(text, nonce, source=ref),
            at=_stamp(document.at),
        )

    return toolset


async def _skill_hits(ctx: RunContext[RunDeps], tokens: set[str]) -> list[PlatformHit]:
    entries = {entry.name: entry for entry in await skill_catalog(ctx)}
    ranked = rank_texts(
        {name: f"{name} {entry.description}" for name, entry in entries.items()},
        tokens,
    )
    return [
        PlatformHit(
            ref=f"skill:{name}",
            source="skills",
            title=name,
            excerpt=entries[name].description,
            at=None,
            matched_by="keyword",
        )
        for name, _ in ranked
    ]


async def _agent_hits(ctx: RunContext[RunDeps], tokens: set[str]) -> list[PlatformHit]:
    roster = await run_catalog(ctx)
    ranked = rank_texts(
        {name: f"{name} {agent.description}" for name, agent in roster.items()},
        tokens,
    )
    return [
        PlatformHit(
            ref=f"agent:{name}",
            source="agents",
            title=name,
            excerpt=roster[name].description,
            at=None,
            matched_by="keyword",
        )
        for name, _ in ranked
    ]


async def _plugin_hits(ctx: RunContext[RunDeps], tokens: set[str]) -> list[PlatformHit]:
    store = ctx.deps.caps.get_optional(PluginStore)
    if store is None:
        return []
    manifests = {
        view.name: view.active
        for view in await store.live(ctx.deps.owner_id)
        if view.active is not None
    }
    ranked = rank_texts(
        {
            name: " ".join([name, m.description, *(t.description for t in m.tools)])
            for name, m in manifests.items()
        },
        tokens,
    )
    return [
        PlatformHit(
            ref=f"plugin:{name}",
            source="plugins",
            title=name,
            excerpt=f"{manifests[name].description} Tools: "
            + ", ".join(f"plugins_{name}_{tool.name}" for tool in manifests[name].tools),
            at=None,
            matched_by="keyword",
        )
        for name, _ in ranked
    ]
