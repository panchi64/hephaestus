"""``platform_search`` / ``platform_read``: one retrieval surface over the whole platform."""

from __future__ import annotations

import tempfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from pydantic_ai import ModelRetry, RunContext, ToolFailed
from pydantic_ai.models.test import TestModel
from pydantic_ai.tools import Tool
from pydantic_ai.usage import RunUsage
from sqlalchemy import Engine
from sqlmodel import Session, select

from core.container import ServiceContainer
from core.vault import Vault
from models.conversation import Conversation, Message
from models.subagent import SubagentRecord
from plugins.routines.models import ScheduledTask, TaskRun
from plugins.routines.services.corpus import routine_runs_adapter
from runs import Run, RunStream
from services.conversations import ConversationStore
from services.corpus import (
    ConversationAdapter,
    CorpusChunkStore,
    CorpusIndex,
    FolderAdapter,
    MemoryAdapter,
    record_adapters,
)
from services.corpus.chunk_store import stitch
from services.memory import MemoryStore
from services.memory_files import MemoryFolder
from services.plugins import PluginStore
from services.registry import ModelRegistry
from services.skills import SkillStore
from tools.deps import RunDeps
from tools.platform import PlatformDocument, PlatformResults, platform_toolset

from ._plugin_helpers import bundle
from .test_conversation_search import (
    DegradedEmbedder,
    FakeEmbedder,
    record_conversation,
    setup_search,
)

OWNER = "operator"


class Platform:
    def __init__(
        self,
        engine: Engine,
        vault: Vault,
        store: ConversationStore,
        index: CorpusIndex,
        memory: MemoryStore,
        skills: SkillStore,
        plugins: PluginStore,
        folder: FolderAdapter,
    ) -> None:
        self.engine: Engine = engine
        self.vault: Vault = vault
        self.store: ConversationStore = store
        self.index: CorpusIndex = index
        self.memory: MemoryStore = memory
        self.skills: SkillStore = skills
        self.plugins: PluginStore = plugins
        self.folder: FolderAdapter = folder
        self.tools: dict[str, Tool[RunDeps]] = platform_toolset().tools

    def ctx(self, conversation_id: str | None = "current") -> RunContext[RunDeps]:
        run = Run(id="r1", kind="chat", owner_id=OWNER, stream=RunStream())
        deps = RunDeps(
            run=run,
            owner_id=OWNER,
            conversation_id=conversation_id,
            caps=ServiceContainer.of(self.index, self.skills, self.plugins),
        )
        return RunContext(deps=deps, model=TestModel(), usage=RunUsage(), tool_call_approved=True)

    async def search(
        self,
        query: str,
        sources: list[str] | None = None,
        since: str | None = None,
        *,
        conversation_id: str | None = "current",
    ) -> PlatformResults:
        result = cast(
            PlatformResults | str,
            await self.tools["search"].function(
                self.ctx(conversation_id), query, sources=sources, since=since
            ),
        )
        assert isinstance(result, PlatformResults)
        return result

    async def read_text(self, ref: str) -> str:
        result = cast(PlatformDocument | str, await self.tools["read"].function(self.ctx(), ref))
        assert isinstance(result, str)
        return result

    async def read(self, ref: str) -> PlatformDocument:
        result = cast(PlatformDocument | str, await self.tools["read"].function(self.ctx(), ref))
        assert isinstance(result, PlatformDocument)
        return result


@pytest.fixture
async def platform() -> AsyncIterator[Platform]:
    built = await make_platform()
    yield built
    await built.store.stop()


async def make_platform() -> Platform:
    """A platform over an in-memory DB; the caller stops ``store``."""
    engine, vault, store, search = await setup_search(DegradedEmbedder())
    embedder = DegradedEmbedder()
    memory = MemoryStore(engine, vault, embedder, MemoryFolder(Path(tempfile.mkdtemp())))
    chunks = CorpusChunkStore(engine, vault, embedder)
    folder = FolderAdapter(engine, chunks, vault.unlocked_event)
    index = CorpusIndex(embedder, ModelRegistry.__new__(ModelRegistry), chunks, folder)
    index.register(folder)
    index.register(MemoryAdapter(memory))
    index.register(ConversationAdapter(search, store))
    for adapter in record_adapters(engine, vault):
        index.register(adapter)
    index.register(routine_runs_adapter(engine, vault))
    return Platform(
        engine,
        vault,
        store,
        index,
        memory,
        SkillStore(engine, vault),
        PluginStore(engine, vault),
        folder,
    )


def _refs(results: PlatformResults) -> list[str]:
    return [hit.ref for hit in results.hits]


async def test_a_fact_from_another_conversation_is_found_and_read_back(platform: Platform):
    older = await record_conversation(
        platform.store, OWNER, ("which port does the staging proxy use", "port 8443")
    )
    results = await platform.search("staging proxy port")
    assert _refs(results) == [f"surf-conversations:{older}"]
    assert results.instruction
    assert "staging proxy" in results.hits[0].excerpt

    document = await platform.read(f"surf-conversations:{older}")
    assert "port 8443" in document.text
    assert document.citations()[0].engagement == "read"


async def test_the_callers_own_conversation_is_never_a_hit(platform: Platform):
    current = await record_conversation(platform.store, OWNER, ("the staging proxy", "uses 8443"))
    results = await platform.search("staging proxy", conversation_id=current)
    assert results.hits == []


async def test_reports_summaries_and_routine_outputs_are_searchable(platform: Platform):
    vault = platform.vault
    conversation = await record_conversation(platform.store, OWNER, ("hello", "hi"))
    now = datetime.now(UTC)
    with Session(platform.engine) as session:
        convo = session.get(Conversation, conversation)
        assert convo is not None
        convo.work_summary_enc = vault.encrypt_str("Migrated the billing service to Postgres.")
        convo.work_summary_at = now
        session.add(convo)
        session.add(
            SubagentRecord(
                owner_id=OWNER,
                parent_conversation_id=conversation,
                child_conversation_id="child",
                run_id="run-x",
                spec_name="explorer",
                handle="flaky-test-hunter",
                task_enc=vault.encrypt_str("Find the flaky integration test"),
                summary_enc=vault.encrypt_str("test_checkout_timeout races the clock"),
                status="done",
                ended_at=now,
            )
        )
        task = ScheduledTask(
            owner_id=OWNER,
            kind="agent",
            title_enc=vault.encrypt_str("Nightly dependency audit"),
            prompt_enc=vault.encrypt_str("audit"),
            schedule_type="once",
            output="chat",
            pre_authorized=[],
        )
        session.add(task)
        session.flush()
        session.add(
            TaskRun(
                task_id=task.id,
                finished_at=now,
                outcome="ok",
                summary_enc=vault.encrypt_str("Three advisories in transitive deps."),
            )
        )
        session.commit()

    summary = await platform.search("billing postgres", sources=["summaries"])
    assert summary.hits[0].source == "summaries"
    report = await platform.search("flaky integration test", sources=["reports"])
    assert report.hits[0].title.startswith("flaky-test-hunter")
    routine = await platform.search("advisories", sources=["routines"])
    assert routine.hits[0].title == "Nightly dependency audit"

    document = await platform.read(report.hits[0].ref)
    assert "races the clock" in document.text and "Find the flaky" in document.text


async def test_since_drops_older_material(platform: Platform):
    memory = await platform.memory.remember(OWNER, "the boiler code is 4471")
    later = (memory.created_at + timedelta(days=1)).isoformat()
    assert (await platform.search("boiler", sources=["memory"])).hits
    assert not (await platform.search("boiler", sources=["memory"], since=later)).hits
    with pytest.raises(ModelRetry):
        _ = await platform.search("boiler", since="last tuesday")


async def test_sources_narrow_the_search(platform: Platform):
    _ = await platform.memory.remember(OWNER, "the boiler code is 4471")
    _ = await record_conversation(platform.store, OWNER, ("the boiler", "is in the cellar"))
    results = await platform.search("boiler", sources=["memory"])
    assert {hit.source for hit in results.hits} == {"memory"}


async def test_the_catalogs_are_searched_by_description(platform: Platform):
    skill = await platform.skills.create(
        OWNER,
        name="release-notes",
        description="Draft release notes from a changelog.",
        body="Collect the merged PRs.",
    )
    _ = await platform.skills.set_published(OWNER, skill.id, True)
    results = await platform.search("changelog", sources=["skills"])
    assert _refs(results) == ["skill:release-notes"]
    assert results.instruction == ""
    assert "load_capability" in await platform.read_text("skill:release-notes")

    agents = await platform.search("researcher", sources=["agents"])
    assert "agent:researcher" in _refs(agents)
    document = await platform.read("agent:researcher")
    assert document.title == "researcher"


async def test_published_plugins_are_searched_by_their_tools(platform: Platform):
    view = await platform.plugins.write_draft(OWNER, "weather", bundle(), source="agent")
    assert _refs(await platform.search("forecast", sources=["plugins"])) == []

    _ = await platform.plugins.publish(OWNER, view.id)
    results = await platform.search("forecast", sources=["plugins"])
    assert _refs(results) == ["plugin:weather"]
    assert "plugins_weather_forecast" in results.hits[0].excerpt
    assert "search_tools" in await platform.read_text("plugin:weather")


async def test_a_file_reads_back_whole(platform: Platform, tmp_path: Path):
    _ = (tmp_path / "notes.txt").write_text(" ".join(f"word{i}" for i in range(1200)))
    folder = platform.folder
    await folder.start()
    source = await platform.index.add_folder(OWNER, str(tmp_path))
    await folder.flush()
    await folder.stop()
    results = await platform.search("word1100", sources=["files"])
    assert results.hits and results.hits[0].source == "files"
    document = await platform.read(f"{source.id}:{results.hits[0].ref.partition(':')[2]}")
    assert document.text.count("word1100") == 1
    assert "word0" in document.text and "word1199" in document.text


async def test_a_ref_that_is_not_one_is_a_retry(platform: Platform):
    with pytest.raises(ModelRetry, match="is not a ref"):
        _ = await platform.read_text("nonsense")


async def test_a_ref_that_opens_nothing_fails_without_a_retry(platform: Platform):
    """A private, deleted or out-of-scope item reads as missing, which a corrected ref
    would not fix, so it spends no retry budget."""
    with pytest.raises(ToolFailed, match=r"nothing could be opened for ref"):
        _ = await platform.read_text("surf-memory:missing")


async def test_searching_files_without_the_corpus_fails_as_unavailable(platform: Platform):
    ctx = platform.ctx()
    ctx.deps.caps = ServiceContainer()
    with pytest.raises(ToolFailed, match=r"error\[unavailable\]: the knowledge corpus"):
        _ = cast(object, await platform.tools["search"].function(ctx, "q", files=["upload-1"]))


async def _counts(platform: Platform, *, include_private: bool = False) -> dict[str, int]:
    rows = await platform.index.list_sources(OWNER, include_private=include_private)
    return {row.source_id: row.doc_count for row in rows}


async def test_source_counts_leave_private_threads_out(platform: Platform):
    empty = await platform.index.list_sources(OWNER)
    assert {(row.doc_count, row.status) for row in empty} == {(0, "empty")}

    now = datetime.now(UTC)
    _ = await record_conversation(platform.store, OWNER, ("hello", "hi"))
    hidden = await record_conversation(platform.store, OWNER, ("secret", "kept"))
    _ = await record_conversation(platform.store, OWNER, ("scratch", "pane"), ephemeral=True)
    with Session(platform.engine) as session:
        convo = session.get(Conversation, hidden)
        assert convo is not None
        convo.private = True
        convo.work_summary_enc = platform.vault.encrypt_str("Something private.")
        convo.work_summary_at = now
        session.add(convo)
        session.commit()

    locked = await _counts(platform)
    assert locked["surf-conversations"] == 1
    assert locked["surf-summaries"] == 0
    opened = await _counts(platform, include_private=True)
    assert opened["surf-conversations"] == 2
    assert opened["surf-summaries"] == 0


async def test_a_private_threads_routine_output_is_neither_counted_nor_found(platform: Platform):
    vault = platform.vault
    thread = await record_conversation(platform.store, OWNER, ("hello", "hi"))
    with Session(platform.engine) as session:
        convo = session.get(Conversation, thread)
        assert convo is not None
        convo.private = True
        session.add(convo)
        task = ScheduledTask(
            owner_id=OWNER,
            kind="agent",
            title_enc=vault.encrypt_str("Audit"),
            prompt_enc=vault.encrypt_str("audit"),
            schedule_type="once",
            output="chat",
            pre_authorized=[],
        )
        session.add(task)
        session.flush()
        session.add(
            TaskRun(
                task_id=task.id,
                conversation_id=thread,
                finished_at=datetime.now(UTC),
                outcome="ok",
                summary_enc=vault.encrypt_str("Three advisories."),
            )
        )
        session.commit()

    assert (await _counts(platform, include_private=True))["surf-routines"] == 0
    assert (await platform.search("advisories", sources=["routines"])).hits == []


async def test_only_sources_that_hold_vectors_offer_a_reindex(platform: Platform):
    rows = await platform.index.list_sources(OWNER)
    assert {row.source_id for row in rows if not row.reindexable} == {
        "surf-summaries",
        "surf-reports",
        "surf-routines",
    }


async def test_reindexing_threads_embeds_the_messages_without_a_vector():
    engine, _vault, store, search = await setup_search(DegradedEmbedder())
    _ = await record_conversation(store, OWNER, ("hello", "hi"))
    store.embedder = FakeEmbedder()
    adapter = ConversationAdapter(search, store)

    assert await adapter.reindex(OWNER) == 2
    assert await adapter.reindex(OWNER) == 0
    with Session(engine) as session:
        assert all(row.embedding_enc for row in session.exec(select(Message)).all())
    await store.stop()


def test_stitching_drops_the_overlap_between_chunks():
    assert stitch(["a b c d", "c d e f", "f g"]) == "a b c d e f g"
