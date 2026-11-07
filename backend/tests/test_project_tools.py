"""The projects block names a project by its path in the agent's home, which the file and
shell tools take as written, never by its folder on the operator's machine."""

from __future__ import annotations

from pathlib import Path

from core.container import ServiceContainer
from core.db import init_db, make_engine
from core.vault import Vault
from services.projects.store import ProjectStore
from services.settings_store import SettingsStore
from tools.deps import PromptContextRequest
from tools.projects import projects_context

OWNER = "operator"


async def _context(tmp_path: Path, *, active: bool, worktree: bool = False) -> str:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    projects = ProjectStore(engine, vault, SettingsStore(engine))
    root = tmp_path / "Pantry App"
    root.mkdir()
    project = await projects.create(OWNER, "Pantry App", str(root))
    other = tmp_path / "Notes"
    other.mkdir()
    _ = await projects.create(OWNER, "Notes", str(other))
    caps = ServiceContainer()
    caps.add(projects)
    return await projects_context(
        PromptContextRequest(
            caps=caps,
            owner_id=OWNER,
            conversation_id="conv-1",
            project_id=project.id if active else None,
            worktree=worktree,
            workspace_key="conv-1",
        )
    )


async def test_every_project_is_named_by_its_home_path(tmp_path: Path):
    block = await _context(tmp_path, active=False)
    assert "/home/agent/projects/pantry-app" in block
    assert "/home/agent/projects/notes" in block
    assert "this conversation's project" not in block


async def test_the_active_project_is_marked_with_its_worktree(tmp_path: Path):
    block = await _context(tmp_path, active=True, worktree=True)
    [line] = [line for line in block.splitlines() if "Pantry App" in line]
    assert "this conversation's project" in line
    assert "/home/agent/worktrees/pantry-app" in line
    assert "uncommitted changes are not in it" in block


async def test_no_store_means_no_block():
    request = PromptContextRequest(
        caps=ServiceContainer(),
        owner_id=OWNER,
        conversation_id=None,
        project_id=None,
        worktree=False,
        workspace_key="k",
    )
    assert await projects_context(request) == ""
