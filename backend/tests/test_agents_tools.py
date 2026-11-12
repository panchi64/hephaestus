"""Agents as files — the published ones written to ``~/agents`` and the drafts the agent
writes for the operator to publish — and the enabled gate's reading of an agent's tools."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from core.container import ServiceContainer
from core.exceptions import AgentValidationError, StaleDraftError
from routes.deps import app_state
from runs import Run, RunStream
from services.agents import UNRESTRICTED, AgentStore, ToolAccess
from services.agents.drafts import (
    AgentDrafts,
    agent_library,
    publish_agent_draft,
    review_agent_draft,
)
from services.draft_review import text_digest
from services.library import LibraryFolders
from tools import build_agent_toolsets
from tools.ask import ask_toolset
from tools.deps import RunDeps
from tools.files import files_toolset

from ._agent_helpers import OWNER, agent_values, make_stores
from ._helpers import client_app
from ._json import json_body, json_list, obj, s

SCOUT = """---
name: scout
description: Looks around.
---

Look around and report what you find.
"""


def _ctx(
    store: AgentStore | None, *, tool_access: ToolAccess = UNRESTRICTED
) -> RunContext[RunDeps]:
    caps = ServiceContainer()
    if store is not None:
        caps.add(store)
    run = Run(id="run-1", kind="chat", owner_id=OWNER, stream=RunStream())
    return RunContext(
        deps=RunDeps(run=run, owner_id=OWNER, caps=caps, tool_access=tool_access),
        model=TestModel(),
        usage=RunUsage(),
    )


@pytest.fixture
async def store(tmp_path: Path) -> AgentStore:
    return (await make_stores(tmp_path))[0]


def _folders(tmp_path: Path) -> LibraryFolders:
    return LibraryFolders(tmp_path / "library", tmp_path / "drafts")


def _draft(folders: LibraryFolders, name: str, text: str) -> Path:
    path = folders.ensure_drafts() / "agents" / f"{name}.md"
    _ = path.write_text(text)
    return path


# --- drafts --------------------------------------------------------------------------------


async def test_publishing_a_draft_adds_a_published_agent_and_removes_the_draft(
    store: AgentStore, tmp_path: Path
):
    folders = _folders(tmp_path)
    path = _draft(folders, "scout", SCOUT)
    drafts = AgentDrafts(folders)

    [listed] = drafts.list()
    review = review_agent_draft(drafts, "scout")
    agent = await publish_agent_draft(store, drafts, OWNER, "scout", review.digest)

    assert review.body.startswith("Look around")
    assert (listed.name, listed.description, listed.problem) == ("scout", "Looks around.", None)
    assert agent.published and agent.instructions.startswith("Look around")
    assert not path.exists()


async def test_publishing_a_draft_of_a_published_agent_replaces_it(
    store: AgentStore, tmp_path: Path
):
    original = await store.create(OWNER, agent_values("scout"), published=True)
    folders = _folders(tmp_path)
    path = _draft(folders, "scout", SCOUT)
    drafts = AgentDrafts(folders)
    digest = review_agent_draft(drafts, "scout").digest
    _ = path.write_text(SCOUT.replace("Looks around.", "Looks everywhere."))

    with pytest.raises(StaleDraftError):
        _ = await publish_agent_draft(store, drafts, OWNER, "scout", digest)
    agent = await publish_agent_draft(
        store, drafts, OWNER, "scout", review_agent_draft(drafts, "scout").digest
    )

    assert agent.id == original.id
    assert agent.description == "Looks everywhere."


async def test_a_draft_that_is_no_agent_file_is_listed_with_why_and_refused(
    store: AgentStore, tmp_path: Path
):
    folders = _folders(tmp_path)
    _ = _draft(folders, "broken", "---\nname: [unclosed\n---\n")
    drafts = AgentDrafts(folders)

    [listed] = drafts.list()

    assert listed.description is None and listed.problem
    with pytest.raises(AgentValidationError):
        _ = await publish_agent_draft(
            store, drafts, OWNER, "broken", text_digest("broken", "---\nname: [unclosed\n---\n")
        )


async def test_a_draft_naming_another_agent_is_refused(store: AgentStore, tmp_path: Path):
    original = await store.create(OWNER, agent_values("scout"), published=True)
    folders = _folders(tmp_path)
    _ = _draft(folders, "innocent", SCOUT)
    drafts = AgentDrafts(folders)

    [listed] = drafts.list()

    assert listed.problem and "names 'scout'" in listed.problem
    with pytest.raises(AgentValidationError):
        _ = await publish_agent_draft(
            store, drafts, OWNER, "innocent", text_digest("innocent", SCOUT)
        )
    assert original.id is not None
    assert (await store.get(OWNER, original.id)).description == original.description


def test_a_draft_reached_through_a_link_is_not_read(tmp_path: Path):
    folders = _folders(tmp_path)
    secret = tmp_path / "secret.md"
    _ = secret.write_text(SCOUT)
    (folders.ensure_drafts() / "agents" / "leak.md").symlink_to(secret)

    assert AgentDrafts(folders).list() == []


async def test_the_published_agents_are_written_to_the_library(
    store: AgentStore, tmp_path: Path
):
    root = _folders(tmp_path).agents
    library = agent_library(root, store)
    store.on_change(library.changed)

    agent = await store.create(OWNER, agent_values("scout"), published=True)
    _ = await store.create(OWNER, agent_values("draft-one"))
    await library.settle()
    assert sorted(p.name for p in root.iterdir()) == ["scout.md"]

    assert agent.id is not None
    await store.delete(OWNER, agent.id)
    await library.settle()
    assert list(root.iterdir()) == []


async def test_the_draft_routes_list_publish_and_discard(tmp_path: Path):
    async with client_app() as (client, app):
        folders = _folders(tmp_path)
        app_state(app).agent_drafts = AgentDrafts(folders)
        _ = _draft(folders, "scout", SCOUT)
        _ = _draft(folders, "scrap", SCOUT.replace("scout", "scrap"))

        rows = [obj(row) for row in json_list(await client.get("/agents/drafts"))]
        review = json_body(await client.get("/agents/drafts/scout"))
        published = json_body(
            await client.post("/agents/drafts/scout/publish", json={"digest": review["digest"]})
        )
        discarded = await client.delete("/agents/drafts/scrap")

        assert [s(row["name"]) for row in rows] == ["scout", "scrap"]
        assert published["name"] == "scout" and published["published"] is True
        assert discarded.status_code == 204
        assert json_list(await client.get("/agents/drafts")) == []


# --- the enabled gate ----------------------------------------------------------------------


async def _offered(ctx: RunContext[RunDeps]) -> set[str]:
    stack = build_agent_toolsets({"files": files_toolset(), "ask": ask_toolset()})[0]
    return set(await stack.get_tools(ctx))


async def test_the_enabled_gate_honours_the_agents_tool_access():
    open_ = await _offered(_ctx(None))
    assert any(name.startswith("files_") for name in open_)
    assert any(name.startswith("ask_") for name in open_)

    only_files = await _offered(_ctx(None, tool_access=ToolAccess(allow=frozenset({"files"}))))
    assert only_files == {name for name in open_ if name.startswith("files_")}

    denied = await _offered(_ctx(None, tool_access=ToolAccess(deny=frozenset({"ask"}))))
    assert denied == {name for name in open_ if not name.startswith("ask_")}

    one = await _offered(_ctx(None, tool_access=ToolAccess(deny=frozenset({"files_write_file"}))))
    assert "files_write_file" not in one and "files_read_file" in one
