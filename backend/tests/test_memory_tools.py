"""Memory as files, and the catalog the engine injects (`MEM-4`)."""

from __future__ import annotations

import os

from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from core.container import ServiceContainer
from prompts.memory import (
    MEMORY_NO_INDEX,
    MEMORY_PINNED_CHARS,
    MEMORY_PINNED_LIMIT,
    MEMORY_PINNED_LONG,
)
from runs import Run, RunStream
from services.memory import MemoryStore
from tools.deps import RunDeps
from tools.memory import memory_catalog_instructions

from .test_memory import OWNER, FakeEmbedder, memory_store


def _ctx(store: MemoryStore | None) -> RunContext[RunDeps]:
    caps = ServiceContainer()
    if store is not None:
        caps.add(store, as_type=MemoryStore)
    run = Run(id="run-1", kind="chat", owner_id=OWNER, stream=RunStream())
    deps = RunDeps(run=run, owner_id=OWNER, conversation_id="conv-1", caps=caps)
    return RunContext(deps=deps, model=TestModel(), usage=RunUsage())


async def _unlocked() -> MemoryStore:
    _engine, vault, store = memory_store(FakeEmbedder())
    await vault.setup("pw")
    return store


# --- catalog --------------------------------------------------------------


async def test_catalog_lists_pins_sorted_by_file_and_counts_the_rest():
    store = await _unlocked()
    a = await store.remember(OWNER, "Call them Sam.", description="Form of address", pinned=True)
    b = await store.remember(OWNER, "Answers short.", description="Answer length", pinned=True)
    _ = await store.remember(OWNER, "The boiler is in the cellar.")

    block = await memory_catalog_instructions(_ctx(store))

    entries = {
        a.id: "Form of address\n  Call them Sam.",
        b.id: "Answer length\n  Answers short.",
    }
    assert "\n".join(f"- {name}: {entries[name]}" for name in sorted(entries)) in block
    assert a.id == "form-of-address.md"
    assert "holds 1 more memory." in block
    assert "boiler" not in block


async def test_a_pin_too_long_to_carry_is_named_and_left_to_be_read():
    store = await _unlocked()
    _ = await store.remember(
        OWNER, "Use tabs.\n\n" + "x" * MEMORY_PINNED_CHARS, description="Style guide", pinned=True
    )
    _ = await store.remember(OWNER, "Be brief.\n\n- No emoji.", description="Tone", pinned=True)

    block = await memory_catalog_instructions(_ctx(store))

    assert f"Style guide\n  {MEMORY_PINNED_LONG}" in block
    assert "Use tabs" not in block
    # One line each, so a pin's own bullets never read as another entry.
    assert "Tone\n  Be brief. - No emoji." in block


async def test_catalog_carries_the_agents_index():
    store = await _unlocked()
    _ = (store.folder.ensure() / "MEMORY.md").write_text("- form-of-address.md: call them Sam\n")

    block = await memory_catalog_instructions(_ctx(store))

    assert "- form-of-address.md: call them Sam" in block
    assert MEMORY_NO_INDEX not in block
    assert await store.list_memories(OWNER) == []


async def test_catalog_says_when_there_is_no_index_to_read():
    assert MEMORY_NO_INDEX in await memory_catalog_instructions(_ctx(await _unlocked()))


async def test_catalog_caps_the_pinned_list_and_counts_the_overflow():
    store = await _unlocked()
    for i in range(MEMORY_PINNED_LIMIT + 2):
        _ = await store.remember(OWNER, f"fact {i}", description=f"fact {i}", pinned=True)

    block = await memory_catalog_instructions(_ctx(store))

    assert block.count("\n- ") == MEMORY_PINNED_LIMIT
    assert "holds 2 more memories." in block


async def test_catalog_is_byte_stable_across_an_unrelated_save():
    store = await _unlocked()
    _ = await store.remember(OWNER, "Call them Sam.", description="Form of address", pinned=True)
    other = await store.remember(OWNER, "x", description="x")
    before = await memory_catalog_instructions(_ctx(store))
    _ = await store.update(OWNER, other.id, content="y")
    assert await memory_catalog_instructions(_ctx(store)) == before


async def test_catalog_is_empty_without_a_store_or_an_unlocked_vault():
    assert await memory_catalog_instructions(_ctx(None)) == ""

    _engine, vault, store = memory_store(FakeEmbedder())
    await vault.setup("pw")
    assert "`~/memory`" in await memory_catalog_instructions(_ctx(store))
    vault.lock()
    assert await memory_catalog_instructions(_ctx(store)) == ""


# --- the files are the memory ------------------------------------------------


async def test_a_file_the_agent_writes_is_a_memory_and_its_edits_are_seen():
    store = await _unlocked()
    path = store.folder.ensure() / "boiler.md"
    head = "---\ndescription: Where the boiler is\n"
    _ = path.write_text(f"{head}pinned: true\n---\nIn the cellar.\n")

    [memory] = await store.list_memories(OWNER)
    assert (memory.id, memory.description, memory.pinned) == ("boiler.md", head[17:-1], True)

    _ = path.write_text(f"{head}---\nIn the attic.\n")
    later = path.stat().st_mtime_ns + 1_000_000
    os.utime(path, ns=(later, later))
    changed = await store.get(OWNER, "boiler.md")
    assert changed.content == "In the attic." and not changed.pinned

    path.unlink()
    assert await store.list_memories(OWNER) == []


async def test_a_link_in_the_folder_is_not_read_as_a_memory():
    store = await _unlocked()
    secret = store.folder.ensure().parent / "secret.txt"
    _ = secret.write_text("the operator's key")
    (store.folder.root / "leak.md").symlink_to(secret)

    assert await store.list_memories(OWNER) == []


async def test_a_save_replaces_a_planted_link_rather_than_writing_through_it():
    store = await _unlocked()
    saved = await store.remember(OWNER, "first", description="Note")
    outside = store.folder.root.parent / "outside.txt"
    _ = outside.write_text("untouched")
    (store.folder.root / saved.id).unlink()
    (store.folder.root / saved.id).symlink_to(outside)

    _ = store.folder.write(saved.id, "replaced")

    assert outside.read_text() == "untouched"
    assert not (store.folder.root / saved.id).is_symlink()
