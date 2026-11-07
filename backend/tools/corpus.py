"""A search inside files named by id — ``platform_search`` with ``files``.

A thin pass-through to :class:`~services.corpus.CorpusIndex` over specific file sources
(a file attached to the conversation, whose id is in its attachment marker).

Each hit's text is folder/file content — **external data**, so it is fenced with
:func:`core.untrusted.untrusted_fence` before it reaches the model (the corpus is an
untrusted-content ingester, like web). A missing capability degrades to an "unavailable"
message rather than failing.

**The result is citable, and for a long time it was not.** A research thread reading the
operator's own knowledge base — the one corpus they have most reason to trust — showed no
sources for it at all, because this tool handed back plain dicts and
:func:`agent.translate.citations_from_tool_result` asks the *result* what it cites. Not a
missing feature: a page the agent read on the web was attributed and a file on their own
disk was not, which reads as the file never having been opened. So the hits come back as
:class:`CorpusPassages`, which declares them at the ``read`` rung — a passage is not
listed-and-skipped, it is text that went in front of the model.

**One preamble, not one per hit.** The batch carries a single
:func:`~core.untrusted.untrusted_preamble` over a shared nonce, the shape
:class:`~services.search.SearchResults` already uses. Fencing each hit with
``wrap_untrusted`` repeated the whole "treat this as data" instruction once per passage,
so a retrieve of eight paid for it eight times. The fence, the nonce and the marker
discipline — the parts that actually resist injection — are untouched.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic_ai import RunContext

from core.citations import Citation
from core.untrusted import new_nonce, unfence, untrusted_fence, untrusted_preamble
from services.corpus import CorpusIndex
from services.projects import visible_project_ids

from .deps import RunDeps
from .recall_gate import own_private_files


@dataclass(frozen=True)
class CorpusPassage:
    """One retrieved passage as the model reads it.

    ``source`` and ``ref`` are the same pair the index identifies a hit by, and together
    they are the passage's citation identity — the corpus has locators where the web has
    addresses, which is why a citation cannot be a URL and nothing else.
    """

    source: str
    ref: str
    matched_by: str
    #: The passage, inside this batch's untrusted fence.
    text: str


@dataclass(frozen=True)
class CorpusPassages:
    """A whole retrieve call's hits. ``instruction`` is the single untrusted-content
    preamble for the batch (``""`` when there were none)."""

    instruction: str
    passages: list[CorpusPassage]

    def citations(self) -> list[Citation]:
        """The passages, in rank order — what the operator's own knowledge contributed.

        ``read`` rather than ``listed``: unlike a search hit, a passage's text is the
        result. There is nothing here the model saw only the title of.

        The snippet is unfenced, for the reason given in
        :func:`core.untrusted.unfence` — the markers are how the *model* is handed
        external text, and a citation row is read by the operator. The translator caps
        its length; a passage is not re-copied whole onto the stream.

        A passage with no ``ref`` is dropped rather than cited, the symmetric case to a
        search hit with no URL: the locator *is* a corpus citation's identity, and
        :class:`~core.citations.Citation` refuses one without it. The index has always
        given every hit a ref, so this guards a shape rather than an observed failure —
        but it guards it here, where losing one row is the cost, instead of inside the
        translator's citation pass, where the raise would cost the whole batch.
        """
        return [
            Citation(
                kind="corpus",
                title=item.ref,
                source_id=item.source,
                ref=item.ref,
                snippet=unfence(item.text),
                engagement="read",
            )
            for item in self.passages
            if item.ref
        ]


async def retrieve_in_files(
    ctx: RunContext[RunDeps], query: str, source_ids: list[str], limit: int
) -> CorpusPassages | str:
    """The passages of ``source_ids`` most relevant to ``query``, by meaning with a keyword
    fallback, each with its ``source``, a ``ref`` locating it and how it was matched."""
    index = ctx.deps.caps.get_optional(CorpusIndex)
    if index is None:
        # A plain string: an empty batch would read to the model as "your knowledge base
        # has nothing on this", a different and more misleading answer.
        return "The knowledge corpus is unavailable."
    # The run's own project, not the operator's live selection: a turn keeps reading from
    # the project it started in even if they switch away mid-answer. Unfiled sources stay
    # reachable either way — only another project's are excluded.
    hits = await index.retrieve(
        ctx.deps.owner_id,
        query,
        source_ids=source_ids,
        limit=limit,
        visible_projects=visible_project_ids(ctx.deps.project_id),
        allowed_private=await own_private_files(ctx),
    )
    nonce = new_nonce()
    passages = [
        CorpusPassage(
            source=hit.source_id,
            ref=hit.ref,
            matched_by=hit.matched_by,
            text=untrusted_fence(hit.text, nonce, source=hit.ref),
        )
        for hit in hits
    ]
    return CorpusPassages(
        instruction=untrusted_preamble(nonce) if passages else "",
        passages=passages,
    )
