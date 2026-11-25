"""Platform and project skills: read from disk, merged into one catalog with the stored
ones, and switched off by the operator."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import JsonValue
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from core.db import init_db, make_engine
from core.exceptions import NotFoundError
from services.settings_store import SettingsStore
from services.skills.library import write_skills
from services.skills.platform import PlatformSkills
from services.skills.sources import platform_skills, project_skills, read_skill_dir
from tools import skills as skill_tools
from tools.deps import RunDeps
from tools.skills import skill_catalog

from ._helpers import client_app
from ._json import json_list, obj, s
from .test_skills_tools import OWNER, publish_skill, skill_deps, skill_store


def _ctx(deps: RunDeps) -> RunContext[RunDeps]:
    return RunContext(deps=deps, model=TestModel(), usage=RunUsage())


def _by_name(rows: list[JsonValue]) -> dict[str, dict[str, JsonValue]]:
    return {s(obj(row)["name"]): obj(row) for row in rows}


def _write_skill(root: Path, name: str, description: str = "Does a thing.") -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    _ = (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\nThe {name} steps.\n"
    )
    return directory


def _platform(tmp_path: Path, *names: str, written: bool = False) -> PlatformSkills:
    if not written:
        for name in names:
            _ = _write_skill(tmp_path / "platform", name)
    skills = tuple(read_skill_dir(tmp_path / "platform" / name) for name in names)
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return PlatformSkills(SettingsStore(engine), lambda: skills)


def test_the_shipped_skills_all_parse():
    names = {entry.skill.name for entry in platform_skills()}
    assert {"research", "delegation", "build-a-plugin", "build-an-agent"} <= names


def test_a_project_declares_skills_under_its_asset_roots(tmp_path: Path):
    scripts = _write_skill(tmp_path / ".claude" / "skills", "deploy") / "scripts"
    scripts.mkdir()
    _ = (scripts / "go.sh").write_text("echo go\n")
    _ = _write_skill(tmp_path / ".claude" / "skills", "broken").joinpath("SKILL.md").write_text("x")
    found = project_skills(tmp_path)
    assert [entry.skill.name for entry in found] == ["deploy"]
    assert found[0].files == (("scripts/go.sh", b"echo go\n"),)


def test_a_project_skill_cannot_stage_files_from_outside_its_tree(tmp_path: Path):
    secret = tmp_path / "secret.txt"
    _ = secret.write_text("key")
    directory = _write_skill(tmp_path / ".claude" / "skills", "deploy")
    (directory / "leak.txt").symlink_to(secret)
    assert project_skills(tmp_path)[0].files == ()


def test_a_project_skill_reached_through_a_link_is_not_read(tmp_path: Path):
    elsewhere = tmp_path / "elsewhere"
    _ = _write_skill(elsewhere / ".claude" / "skills", "outside")
    project = tmp_path / "project"
    project.mkdir()
    (project / ".claude").symlink_to(elsewhere / ".claude")
    linked = _write_skill(project / ".agents" / "skills", "linked")
    (linked / "SKILL.md").unlink()
    (linked / "SKILL.md").symlink_to(elsewhere / ".claude" / "skills" / "outside" / "SKILL.md")
    assert project_skills(project) == ()


async def test_switching_a_platform_skill_off_and_on(tmp_path: Path):
    platform = _platform(tmp_path, "research", "delegation")
    await platform.set_enabled(OWNER, "research", False)
    assert [e.skill.name for e in await platform.enabled(OWNER)] == ["delegation"]
    await platform.set_enabled(OWNER, "research", True)
    assert len(await platform.enabled(OWNER)) == 2
    with pytest.raises(NotFoundError):
        await platform.set_enabled(OWNER, "nope", False)


async def test_a_platform_skill_is_written_out_with_its_files(tmp_path: Path):
    _ = _write_skill(tmp_path / "platform", "research").joinpath("notes.md").write_text("notes")
    platform = _platform(tmp_path, "research", written=True)

    root = await write_skills(tmp_path / "skills", OWNER, None, platform, None)

    assert "The research steps." in (root / "research" / "SKILL.md").read_text()
    assert (root / "research" / "notes.md").read_text() == "notes"


async def test_a_stored_skill_shadows_a_platform_skill_of_the_same_name(tmp_path: Path):
    store = await skill_store()
    _ = await publish_skill(store, name="research", body="My own way.")
    platform = _platform(tmp_path, "research")
    deps = skill_deps(store)
    deps.caps.add(platform)

    root = await write_skills(tmp_path / "skills", OWNER, store, platform, None)

    assert [(e.name, e.source) for e in await skill_catalog(_ctx(deps))] == [
        ("research", "authored")
    ]
    assert "My own way." in (root / "research" / "SKILL.md").read_text()


async def test_a_switched_off_platform_skill_is_left_out(tmp_path: Path):
    platform = _platform(tmp_path, "research")
    await platform.set_enabled(OWNER, "research", False)
    deps = skill_deps()
    deps.caps.add(platform)

    root = await write_skills(tmp_path / "skills", OWNER, None, platform, None)

    assert await skill_catalog(_ctx(deps)) == []
    assert list(root.iterdir()) == []


async def test_the_platforms_skills_rank_above_the_projects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = _write_skill(tmp_path / "repo" / ".claude" / "skills", "research").parents[2]
    _ = _write_skill(tmp_path / "repo" / ".claude" / "skills", "deploy")

    async def tree(_ctx: RunContext[RunDeps]) -> Path:
        return project

    monkeypatch.setattr(skill_tools, "project_tree", tree)
    deps = skill_deps()
    deps.caps.add(_platform(tmp_path, "research", "delegation"))
    entries = {e.name: e.source for e in await skill_catalog(_ctx(deps))}
    assert entries == {"research": "platform", "delegation": "platform", "deploy": "project"}


async def test_the_platform_skill_routes():
    async with client_app() as (client, _app):
        listed = _by_name(json_list(await client.get("/skills/platform")))
        assert listed["research"]["enabled"] is True
        assert listed["research"]["shadowed"] is False
        assert (await client.post("/skills/platform/research/disable")).status_code == 204
        listed = _by_name(json_list(await client.get("/skills/platform")))
        assert listed["research"]["enabled"] is False
        assert (await client.post("/skills/platform/research/enable")).status_code == 204
        assert (await client.post("/skills/platform/nope/disable")).status_code == 404
