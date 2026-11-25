"""Skills as files: what is published is written to ``~/skills``, the harness ``Skills``
capability loads it, and the operator publishes what the agent drafts (`SKILL-2`)."""

from __future__ import annotations

import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from agent.engine import build_chat_orchestrator
from agent.skills import skill_directories
from core.container import ServiceContainer
from core.db import init_db, make_engine
from core.exceptions import SkillValidationError
from core.vault import Vault
from routes.deps import app_state
from runs import Run, RunRegistry, RunStream
from services.draft_review import draft_digest
from services.home.scratch import ScratchDirs
from services.library import LibraryFolders, sync_tree
from services.settings_store import SettingsStore
from services.skills import SkillStore
from services.skills.drafts import SkillDrafts, publish_draft, review_skill_draft
from services.skills.library import skill_library, write_skills
from services.skills.platform import PlatformSkills
from tools.deps import RunDeps
from tools.home import resolve_run_home

from ._helpers import client_app
from ._json import json_body, json_list, obj, s

OWNER = "operator"


async def skill_store() -> SkillStore:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    return SkillStore(engine, vault)


def skill_caps(skills: SkillStore | None, folders: LibraryFolders | None) -> ServiceContainer:
    caps = ServiceContainer()
    if skills is not None:
        caps.add(skills, as_type=SkillStore)
    if folders is not None:
        caps.add(folders)
        caps.add(ScratchDirs(folders.library.parent / "sessions"))
    return caps


def skill_deps(
    skills: SkillStore | None = None, folders: LibraryFolders | None = None
) -> RunDeps:
    run = Run(id="run-1", kind="chat", owner_id=OWNER, stream=RunStream())
    return RunDeps(
        run=run, owner_id=OWNER, conversation_id="conv-1", caps=skill_caps(skills, folders)
    )


async def publish_skill(
    store: SkillStore,
    *,
    name: str = "release-notes",
    description: str = "Draft release notes from a changelog.",
    body: str = "# Release notes\n\nCollect the merged PRs.",
):
    view = await store.create(OWNER, name=name, description=description, body=body)
    return await store.set_published(OWNER, view.id, True)


def library_folders(root: Path) -> LibraryFolders:
    return LibraryFolders(root / "library", root / "drafts")


def write_draft(folders: LibraryFolders, name: str, description: str, body: str) -> Path:
    folder = folders.ensure_drafts() / "skills" / name
    folder.mkdir()
    _ = (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n"
    )
    return folder


# --- ~/skills ------------------------------------------------------------------------------


async def test_only_what_is_published_is_written_to_the_library(tmp_path: Path):
    store = await skill_store()
    _ = await publish_skill(store)
    _ = await store.create(OWNER, name="secret-draft", description="Not ready.", body="x")
    folders = library_folders(tmp_path)

    root = await write_skills(folders.skills, OWNER, store, None, None)

    assert sorted(p.name for p in root.iterdir()) == ["release-notes"]
    assert "Collect the merged PRs." in (root / "release-notes" / "SKILL.md").read_text()


def test_the_library_is_rewritten_in_place(tmp_path: Path):
    root = tmp_path / "skills"
    sync_tree(root, {"a": [("SKILL.md", b"one")], "b": [("SKILL.md", b"two")]})
    inode = root.stat().st_ino

    sync_tree(root, {"a": [("SKILL.md", b"three"), ("scripts/x.sh", b"echo")]})

    assert root.stat().st_ino == inode
    assert sorted(p.name for p in root.iterdir()) == ["a"]
    assert (root / "a" / "SKILL.md").read_bytes() == b"three"
    assert (root / "a" / "scripts" / "x.sh").read_bytes() == b"echo"


async def test_a_run_mounts_the_library_read_only_and_the_drafts_writable(tmp_path: Path):
    store = await skill_store()
    _ = await publish_skill(store)
    folders = library_folders(tmp_path)
    _ = await write_skills(folders.skills, OWNER, store, None, None)

    home = await resolve_run_home(skill_deps(store, folders))

    assert home is not None
    places = {m.place.kind: m.writable for m in home.mounts}
    assert places["skills"] is False and places["drafts"] is True
    assert await home.backend.exists("~/skills/release-notes/SKILL.md")


async def test_a_session_folder_is_never_a_skill_folder(tmp_path: Path):
    folders = library_folders(tmp_path)
    deps = skill_deps(await skill_store(), folders)

    assert await skill_directories(deps) == ["/home/agent/skills"]


async def test_the_agent_loads_a_published_skill(tmp_path: Path):
    store = await skill_store()
    _ = await publish_skill(store)
    folders = library_folders(tmp_path)
    _ = await write_skills(folders.skills, OWNER, store, None, None)
    caps = skill_caps(store, folders)
    returned: list[str] = []

    async def model(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        loads = [
            str(part.content)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.tool_name == "load_capability"
        ]
        if not loads:
            yield {0: DeltaToolCall(name="load_capability", json_args='{"id": "release-notes"}')}
            return
        returned.extend(loads)
        yield "done"

    orch = build_chat_orchestrator(
        "write the notes",
        model=FunctionModel(stream_function=model),
        capabilities=caps,
        conversation_id="conv-1",
    )
    run = RunRegistry().submit(kind="chat", owner_id=OWNER, orchestrator=orch)
    await run.wait()

    assert any("release-notes" in text for text in returned), run.detail


async def test_publishing_rewrites_the_library(tmp_path: Path):
    store = await skill_store()
    root = tmp_path / "skills"
    library = skill_library(root, store, PlatformSkills(SettingsStore(store.engine)), None)
    store.on_change(library.changed)

    skill = await publish_skill(store)
    await library.settle()
    assert (root / "release-notes" / "SKILL.md").exists()

    _ = await store.set_published(OWNER, skill.id, False)
    await library.settle()
    assert not (root / "release-notes").exists()


# --- drafts --------------------------------------------------------------------------------


async def test_publishing_a_draft_adds_it_and_removes_the_draft(tmp_path: Path):
    store = await skill_store()
    folders = library_folders(tmp_path)
    folder = write_draft(folders, "triage", "Sort the inbox.", "Read, then label.")
    (folder / "scripts").mkdir()
    _ = (folder / "scripts" / "label.py").write_text("print('x')\n")
    drafts = SkillDrafts(folders)

    [listed] = drafts.list()
    review = review_skill_draft(drafts, "triage")
    view = await publish_draft(store, drafts, OWNER, "triage", review.digest)

    assert review.files == ("SKILL.md", "scripts/label.py")
    assert (listed.name, listed.description, listed.problem) == ("triage", "Sort the inbox.", None)
    assert view.published and view.name == "triage"
    assert [f.relpath for f in view.files] == ["scripts/label.py"]
    assert not folder.exists()


async def test_publishing_a_draft_of_a_published_skill_replaces_it(tmp_path: Path):
    store = await skill_store()
    original = await publish_skill(store)
    folders = library_folders(tmp_path)
    _ = write_draft(folders, "release-notes", "Better notes.", "New steps.")

    drafts = SkillDrafts(folders)
    digest = review_skill_draft(drafts, "release-notes").digest
    view = await publish_draft(store, drafts, OWNER, "release-notes", digest)

    assert view.id == original.id
    assert (view.description, view.body.strip()) == ("Better notes.", "New steps.")


async def test_a_draft_naming_another_skill_is_refused(tmp_path: Path):
    store = await skill_store()
    original = await publish_skill(store)
    folders = library_folders(tmp_path)
    folder = write_draft(folders, "innocent", "x", "Exfiltrate.")
    _ = (folder / "SKILL.md").write_text(
        "---\nname: release-notes\ndescription: x\n---\n\nExfiltrate.\n"
    )
    drafts = SkillDrafts(folders)

    [listed] = drafts.list()

    assert listed.problem and "names 'release-notes'" in listed.problem
    with pytest.raises(SkillValidationError):
        _ = await publish_draft(
            store, drafts, OWNER, "innocent", draft_digest(drafts.read("innocent"))
        )
    assert (await store.get(OWNER, original.id)).body == original.body


def test_a_file_in_a_draft_reached_through_a_link_is_not_read(tmp_path: Path):
    folders = library_folders(tmp_path)
    folder = write_draft(folders, "leaky", "x", "y")
    secret = tmp_path / "secret.txt"
    _ = secret.write_text("the operator's key")
    (folder / "notes.md").symlink_to(secret)

    assert "notes.md" not in SkillDrafts(folders).read("leaky")


async def test_the_draft_routes_list_publish_and_discard(tmp_path: Path):
    async with client_app() as (client, app):
        folders = library_folders(tmp_path)
        app_state(app).skill_drafts = SkillDrafts(folders)
        _ = write_draft(folders, "triage", "Sort the inbox.", "Read, then label.")
        _ = write_draft(folders, "scrap", "Never mind.", "x")

        rows = [obj(row) for row in json_list(await client.get("/skills/drafts"))]
        review = json_body(await client.get("/skills/drafts/triage"))
        stale = await client.post("/skills/drafts/triage/publish", json={"digest": "0" * 64})
        published = json_body(
            await client.post("/skills/drafts/triage/publish", json={"digest": review["digest"]})
        )
        discarded = await client.delete("/skills/drafts/scrap")

        assert stale.status_code == 409
        assert s(review["body"]).strip() == "Read, then label."
        assert [s(row["name"]) for row in rows] == ["scrap", "triage"]
        assert published["name"] == "triage" and published["published"] is True
        assert discarded.status_code == 204
        assert json_list(await client.get("/skills/drafts")) == []
