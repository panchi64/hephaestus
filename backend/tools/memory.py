"""Memory in the agent's turn: the catalog in its instructions, and what the operator's
message recalls in its prompt.

Memory is files the agent reads and writes at ``~/memory`` with its file and shell tools
(``services/memory_files.py``); there are no memory tools.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import replace
from pathlib import Path

from cryptography.exceptions import InvalidTag
from pydantic_ai import RunContext

from core.untrusted import untrusted_fence, untrusted_preamble
from core.vault import VaultLocked
from prompts.memory import (
    MEMORY_CATALOG,
    MEMORY_INDEX,
    MEMORY_INDEX_CHARS,
    MEMORY_NO_INDEX,
    MEMORY_OTHERS,
    MEMORY_PINNED,
    MEMORY_PINNED_CHARS,
    MEMORY_PINNED_LIMIT,
    MEMORY_PINNED_LONG,
    MEMORY_PINS_SET_ASIDE,
    MEMORY_RECALLED,
    MEMORY_RECALLED_LIMIT,
    MEMORY_RECALLED_SIMILARITY,
)
from services.home.within import read_within
from services.memory import MemoryCatalog, MemoryStore, PinnedMemory

from .deps import PromptContextRequest, RunDeps
from .standing_files import left_by_agent, set_aside


def memory_catalog_block(catalog: MemoryCatalog) -> str:
    """Where memory lives, the agent's index, the pinned memories and a count of the rest."""
    index = (catalog.index or "").strip()
    if len(index) > MEMORY_INDEX_CHARS:
        index = index[:MEMORY_INDEX_CHARS].rsplit("\n", 1)[0] + "\n…"
    pinned = "\n".join(_pinned_entry(memory) for memory in catalog.pinned)
    others = (
        MEMORY_OTHERS.format(
            count=f"{catalog.others} more memor{'y' if catalog.others == 1 else 'ies'}"
        )
        if catalog.others
        else ""
    )
    return MEMORY_CATALOG.format(
        index=MEMORY_INDEX.format(text=_fenced_index(index)) if index else MEMORY_NO_INDEX,
        pinned=MEMORY_PINNED.format(entries=pinned) if pinned else "",
        others=others,
    )


def _pinned_entry(memory: PinnedMemory) -> str:
    content = " ".join(memory.content.split())
    if len(content) > MEMORY_PINNED_CHARS:
        content = MEMORY_PINNED_LONG
    return f"- {memory.id}: {memory.description}\n  {content}"


def _fenced_index(index: str) -> str:
    """The index as data: it is rewritten on every save without asking, so a page that
    talked the agent into a line would otherwise reach every conversation's instructions.
    The nonce comes from the text so the instruction head stays the same between saves."""
    nonce = hashlib.sha256(index.encode()).hexdigest()[:16]
    fence = untrusted_fence(index, nonce, source="~/memory/MEMORY.md")
    return f"{untrusted_preamble(nonce)}\n{fence}"


async def memory_catalog_instructions(ctx: RunContext[RunDeps]) -> str:
    """The memory block (`MEM-4`) as a dynamic instruction, current every turn. Empty while
    the vault is locked: the descriptions are sealed."""
    store = ctx.deps.caps.get_optional(MemoryStore)
    if store is None:
        return ""
    try:
        catalog = await store.catalog(ctx.deps.owner_id, limit=MEMORY_PINNED_LIMIT)
    except VaultLocked, InvalidTag:
        return ""
    kept, aside = await without_unapproved_pins(ctx.deps, store.folder.root, catalog)
    block = memory_catalog_block(kept)
    if aside:
        block += MEMORY_PINS_SET_ASIDE.format(files=", ".join(sorted(aside)))
    return block


async def without_unapproved_pins(
    deps: RunDeps, root: Path, catalog: MemoryCatalog
) -> tuple[MemoryCatalog, set[str]]:
    """``catalog`` with each pinned memory the agent left unapproved counted among the rest,
    and those memories' files: a pin reaches every conversation, so it takes an approved
    write (``tools/standing_files.py``)."""
    hosts = {memory.id: root / memory.id for memory in catalog.pinned}
    recorded = await left_by_agent(deps, hosts.values())
    if not recorded:
        return catalog, set()
    contents = await asyncio.to_thread(
        lambda: {memory_id: read_within(root, memory_id) for memory_id in hosts}
    )
    left = {
        memory_id
        for memory_id, host in hosts.items()
        if (found := contents[memory_id]) is not None and set_aside(recorded, [host], found[0])
    }
    if not left:
        return catalog, set()
    kept = replace(
        catalog,
        pinned=[memory for memory in catalog.pinned if memory.id not in left],
        others=catalog.others + len(left),
    )
    return kept, left


async def memory_recall_context(request: PromptContextRequest) -> str:
    """The memories the operator's message recalls, for the tail of an attended turn.

    Put in front of the model before its first request because it plans its calls up
    front: a recall it makes itself goes out beside the lookups the answer would have made
    unnecessary. Only close matches by meaning are carried, so a weak one costs nothing and
    a degraded embedder carries none."""
    store = request.caps.get_optional(MemoryStore)
    if store is None or not request.attended or not request.prompt_text.strip():
        return ""
    try:
        hits = await store.recall(request.owner_id, request.prompt_text)
    except VaultLocked, InvalidTag:
        return ""
    strong = [
        h.memory
        for h in hits
        if h.similarity is not None and h.similarity >= MEMORY_RECALLED_SIMILARITY
    ][:MEMORY_RECALLED_LIMIT]
    if not strong:
        return ""
    entries = "\n".join(f"- {m.description}: {m.content}" for m in strong)
    return MEMORY_RECALLED.format(entries=entries)
