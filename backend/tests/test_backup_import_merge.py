"""`BACKUP-2`: importing merges — no duplicates, every record stamped with the operator."""

from __future__ import annotations

import gzip
import json
import tempfile
from io import BytesIO
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from core.db import init_db, make_engine
from core.vault import Vault
from models._backup import BackupSpec
from models.memory import Memory
from models.registry import ModelRole
from models.skill import Skill, SkillFile
from services.agent_models import AgentModels, ChoosableModel, ModelPin
from services.agents import AgentStore
from services.backup import (
    BackupFormatError,
    BackupSecretError,
    BackupService,
    discover_entities,
    sections,
)
from services.backup.envelope import open_file, seal
from services.backup.manifest import section_order
from services.memory import MemoryStore
from services.memory_files import MemoryFolder
from services.projects import ProjectStore
from services.registry import ModelRegistry
from services.settings_store import SettingsStore
from services.skills import SkillStore

from ._json import obj, parse_json
from .test_backup_threads import table
from .test_memory import DegradedEmbedder

OWNER = "operator"
OTHER_OWNER = "someone-else"
BACKUP_SECRET = "correct horse battery staple"


async def _host(tmp_path: Path, name: str) -> tuple[Engine, Vault, BackupService]:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / f"{name}-keyfile.json")
    await vault.setup(f"{name}-password")
    return engine, vault, BackupService(engine, vault, SettingsStore(engine))


async def saved(source: BackupService, owner_id: str, include: list[str] | None = None) -> BytesIO:
    """An export as the file it is saved to."""
    file, _ = await source.export(owner_id, BACKUP_SECRET, include=include)
    return BytesIO(b"".join(file.chunks()))


def _memories(engine: Engine, vault: Vault) -> MemoryStore:
    folder = MemoryFolder(Path(tempfile.mkdtemp()) / "memory")
    return MemoryStore(engine, vault, DegradedEmbedder(), folder)


def _count(
    engine: Engine, model: type[Memory] | type[Skill] | type[SkillFile], owner_id: str = OWNER
) -> int:
    with Session(engine) as session:
        return len(list(session.exec(select(model).where(model.owner_id == owner_id)).all()))


async def test_reimporting_the_same_file_twice_changes_nothing(tmp_path: Path):
    source_engine, source_vault, source = await _host(tmp_path, "source")
    store = _memories(source_engine, source_vault)
    _ = await store.remember(OWNER, "Deploys go out on Thursdays")
    _ = await store.remember(OWNER, "The wifi password is on the fridge")
    envelope = await saved(source, OWNER)

    target_engine, _target_vault, target = await _host(tmp_path, "target")
    first = await target.import_backup(OWNER, BACKUP_SECRET, envelope)
    assert first.imported["memories"] == 2
    assert first.skipped["memories"] == 0

    second = await target.import_backup(OWNER, BACKUP_SECRET, envelope)
    assert second.imported["memories"] == 0
    assert second.skipped["memories"] == 2
    assert _count(target_engine, Memory) == 2


async def test_a_record_that_exists_by_natural_key_is_not_duplicated(tmp_path: Path):
    source_engine, source_vault, source = await _host(tmp_path, "source")
    _ = await _memories(source_engine, source_vault).remember(OWNER, "Deploys go out on Thursdays")
    envelope = await saved(source, OWNER)

    # The target already knows this fact — same content, its own row, its own id.
    target_engine, target_vault, target = await _host(tmp_path, "target")
    _ = await _memories(target_engine, target_vault).remember(OWNER, "Deploys go out on Thursdays")

    report = await target.import_backup(OWNER, BACKUP_SECRET, envelope)
    assert report.imported["memories"] == 0
    assert report.skipped["memories"] == 1
    assert _count(target_engine, Memory) == 1


async def test_imported_records_are_attributed_to_the_importing_operator(tmp_path: Path):
    source_engine, source_vault, source = await _host(tmp_path, "source")
    # Exported by one owner…
    _ = await _memories(source_engine, source_vault).remember(OTHER_OWNER, "A fact")
    envelope = await saved(source, OTHER_OWNER)

    # …imported by another: the ownership seam is re-stamped, not carried over.
    target_engine, _target_vault, target = await _host(tmp_path, "target")
    report = await target.import_backup(OWNER, BACKUP_SECRET, envelope)

    assert report.imported["memories"] == 1
    assert _count(target_engine, Memory, OWNER) == 1
    assert _count(target_engine, Memory, OTHER_OWNER) == 0


async def test_a_skill_and_its_files_survive_the_round_trip(tmp_path: Path):
    source_engine, source_vault, source = await _host(tmp_path, "source")
    skills = SkillStore(source_engine, source_vault)
    skill = await skills.create(
        OWNER, name="deploy-runbook", description="How we ship", body="1. Push."
    )
    _ = await skills.put_file(OWNER, skill.id, "scripts/ship.sh", b"#!/bin/sh\necho shipping\n")
    envelope = await saved(source, OWNER, include=["skills"])

    target_engine, target_vault, target = await _host(tmp_path, "target")
    report = await target.import_backup(OWNER, BACKUP_SECRET, envelope)
    assert report.imported["skills"] == 2  # the skill plus its one file

    restored = await SkillStore(target_engine, target_vault).list_skills(OWNER)
    assert [s.name for s in restored] == ["deploy-runbook"]
    # Ids are preserved, so the file arrives still attached to its skill — nothing to remap.
    assert _count(target_engine, SkillFile) == 1
    body = await SkillStore(target_engine, target_vault).file_content(
        OWNER, restored[0].id, "scripts/ship.sh"
    )
    assert body == b"#!/bin/sh\necho shipping\n"

    # And a second import of the same bundle adds nothing.
    again = await target.import_backup(OWNER, BACKUP_SECRET, envelope)
    assert again.imported["skills"] == 0
    assert _count(target_engine, Skill) == 1


async def test_include_limits_what_a_restore_touches(tmp_path: Path):
    source_engine, source_vault, source = await _host(tmp_path, "source")
    _ = await _memories(source_engine, source_vault).remember(OWNER, "A fact")
    _ = await SkillStore(source_engine, source_vault).create(
        OWNER, name="a-skill", description="d", body="b"
    )
    envelope = await saved(source, OWNER)

    target_engine, _, target = await _host(tmp_path, "target")
    report = await target.import_backup(OWNER, BACKUP_SECRET, envelope, include=["memories"])
    assert report.imported["memories"] == 1
    assert "skills" not in report.imported
    assert _count(target_engine, Skill) == 0


async def test_a_wrong_secret_or_a_foreign_file_is_refused(tmp_path: Path):
    source_engine, source_vault, source = await _host(tmp_path, "source")
    _ = await _memories(source_engine, source_vault).remember(OWNER, "A fact")
    envelope = await saved(source, OWNER)

    _, _, target = await _host(tmp_path, "target")
    with pytest.raises(BackupSecretError):
        _ = await target.import_backup(OWNER, "wrong-secret", envelope)
    with pytest.raises(BackupFormatError):
        _ = await target.import_backup(OWNER, BACKUP_SECRET, BytesIO(b'{"format": "other"}'))


# --- regression: a skipped parent must not orphan its children -------------


async def test_files_of_a_skipped_skill_land_on_the_local_skill(tmp_path: Path):
    """The target already has a "triage" skill under its own id, so the incoming skill is
    skipped by natural key — but its files are still imported. Carrying the *file's*
    skill_id they insert pointing at a skill this host has never had: nothing errors
    (skill_id has no foreign key), the rows are just unreachable from the skill they
    belong to, and the operator sees a restored skill with none of its files."""
    source_engine, source_vault, source = await _host(tmp_path, "source")
    source_skills = SkillStore(source_engine, source_vault)
    skill = await source_skills.create(
        OWNER, name="triage", description="How we triage", body="1. Read the page."
    )
    _ = await source_skills.put_file(OWNER, skill.id, "run.sh", b"#!/bin/sh\necho triage\n")
    envelope = await saved(source, OWNER, include=["skills"])

    target_engine, target_vault, target = await _host(tmp_path, "target")
    target_skills = SkillStore(target_engine, target_vault)
    local = await target_skills.create(
        OWNER, name="triage", description="The target's own", body="1. Ignore it."
    )
    assert local.id != skill.id  # same skill by name, different id — the whole point

    report = await target.import_backup(OWNER, BACKUP_SECRET, envelope)
    assert report.skipped["skills"] == 1  # the skill itself, already present
    assert report.imported["skills"] == 1  # its file, which the target lacked

    with Session(target_engine) as session:
        files = list(session.exec(select(SkillFile)).all())
    assert [f.skill_id for f in files] == [local.id], "the file must hang off the local skill"
    body = await target_skills.file_content(OWNER, local.id, "run.sh")
    assert body == b"#!/bin/sh\necho triage\n"


async def test_a_file_the_local_skill_already_has_is_not_duplicated(tmp_path: Path):
    """The corollary: once the child's reference is rewritten, its natural key
    ("skill_id", "relpath") lines up with the local row's, so the duplicate is recognized
    and skipped. Reparenting *after* the identity test would compare the file's skill_id,
    miss the match, and insert a second copy of a file the skill already has."""
    source_engine, source_vault, source = await _host(tmp_path, "source")
    source_skills = SkillStore(source_engine, source_vault)
    skill = await source_skills.create(OWNER, name="triage", description="d", body="b")
    _ = await source_skills.put_file(OWNER, skill.id, "run.sh", b"from the backup\n")
    envelope = await saved(source, OWNER, include=["skills"])

    target_engine, target_vault, target = await _host(tmp_path, "target")
    target_skills = SkillStore(target_engine, target_vault)
    local = await target_skills.create(OWNER, name="triage", description="d", body="b")
    _ = await target_skills.put_file(OWNER, local.id, "run.sh", b"already here\n")

    report = await target.import_backup(OWNER, BACKUP_SECRET, envelope)
    assert report.imported["skills"] == 0
    assert _count(target_engine, SkillFile) == 1
    # The local copy wins — a merge never overwrites what this host already decided.
    assert await target_skills.file_content(OWNER, local.id, "run.sh") == b"already here\n"


async def test_a_role_chain_repoints_at_a_skipped_endpoint(tmp_path: Path):
    """Same shape, list-valued: ModelRole.endpoint_ids is a JSON array of endpoint ids.
    The target already has an endpoint named "workstation", so the incoming one is
    skipped — and the role that binds it would restore pointing at an id that resolves to
    nothing, leaving the operator with a role bound to a phantom endpoint."""
    source_engine, source_vault, source = await _host(tmp_path, "source")
    source_registry = ModelRegistry(source_engine, source_vault)
    endpoint = await source_registry.create_endpoint(
        OWNER, name="workstation", base_url="http://source.invalid/v1"
    )
    await source_registry.set_role(OWNER, "main", [endpoint.id])
    envelope = await saved(source, OWNER, include=["settings"])

    target_engine, target_vault, target = await _host(tmp_path, "target")
    target_registry = ModelRegistry(target_engine, target_vault)
    local = await target_registry.create_endpoint(
        OWNER, name="workstation", base_url="http://target.invalid/v1"
    )
    assert local.id != endpoint.id

    _ = await target.import_backup(OWNER, BACKUP_SECRET, envelope)

    with Session(target_engine) as session:
        role = session.exec(select(ModelRole).where(ModelRole.role == "main")).one()
    assert role.endpoint_ids == [local.id], "the chain must name an endpoint that exists here"
    # And it resolves — the reason the id matters at all.
    assert (await target_registry.get_endpoint(OWNER, role.endpoint_ids[0])).name == "workstation"


async def test_an_endpoint_saved_with_a_run_limit_restores_without_it(tmp_path: Path):
    """Backups from before capacity was learned carry the operator's old limit."""
    source_engine, source_vault, source = await _host(tmp_path, "source")
    _ = await ModelRegistry(source_engine, source_vault).create_endpoint(
        OWNER, name="workstation", base_url="http://source.invalid/v1", model="m"
    )
    file = await saved(source, OWNER, include=["settings"])
    payload = obj(parse_json(gzip.decompress(open_file(BACKUP_SECRET, file).payload)))
    table(payload, "settings", "ModelEndpoint")[0]["max_concurrent_runs"] = 3
    older = b"".join(seal(BACKUP_SECRET, gzip.compress(json.dumps(payload).encode())).chunks())

    target_engine, target_vault, target = await _host(tmp_path, "target")
    report = await target.import_backup(OWNER, BACKUP_SECRET, BytesIO(older))

    assert report.unread == {"settings": ["ModelEndpoint.max_concurrent_runs"]}
    [restored] = await ModelRegistry(target_engine, target_vault).list_endpoints(OWNER)
    assert (restored.name, restored.model) == ("workstation", "m")


async def test_agents_and_preferences_follow_the_endpoint_and_project_already_here(tmp_path: Path):
    """The host has the same endpoint and project under ids of its own, so everything in the
    file that names the source's has to end up naming these."""
    folder = tmp_path / "site"
    folder.mkdir()
    source_engine, source_vault, source = await _host(tmp_path, "source")
    target_engine, target_vault, target = await _host(tmp_path, "target")
    theirs = await ModelRegistry(source_engine, source_vault).create_endpoint(
        OWNER, name="workstation", base_url="http://source.invalid/v1"
    )
    ours = await ModelRegistry(target_engine, target_vault).create_endpoint(
        OWNER, name="workstation", base_url="http://target.invalid/v1"
    )
    source_settings, target_settings = SettingsStore(source_engine), SettingsStore(target_engine)
    source_projects = ProjectStore(source_engine, source_vault, source_settings)
    target_projects = ProjectStore(target_engine, target_vault, target_settings)
    their_project = await source_projects.create(OWNER, "Site", str(folder))
    our_project = await target_projects.create(OWNER, "Site", str(folder))
    assert (their_project.id, theirs.id) != (our_project.id, ours.id)

    await source_projects.activate(OWNER, their_project.id)
    _ = await AgentStore(source_engine, source_vault).create(
        OWNER, {"name": "scout", "description": "Looks", "endpoint_id": theirs.id, "model": "m"}
    )
    source_models = AgentModels(source_settings)
    await source_models.set_pin(OWNER, "builtin:explorer", ModelPin(endpoint_id=theirs.id))
    await source_models.set_choosable(OWNER, [ChoosableModel(endpoint_id=theirs.id, model="m")])

    report = await target.import_backup(OWNER, BACKUP_SECRET, await saved(source, OWNER))

    assert report.skipped["settings"] == 2
    [agent] = await AgentStore(target_engine, target_vault).list(OWNER)
    assert (agent.endpoint_id, agent.model) == (ours.id, "m")
    assert await target_projects.active_id(OWNER) == our_project.id
    target_models = AgentModels(target_settings)
    assert (await target_models.pins(OWNER))["builtin:explorer"].endpoint_id == ours.id
    assert [m.endpoint_id for m in await target_models.choosable(OWNER)] == [ours.id]


async def test_a_restored_project_takes_over_a_folder_one_thread_was_given(tmp_path: Path):
    folder = tmp_path / "site"
    folder.mkdir()
    source_engine, source_vault, source = await _host(tmp_path, "source")
    target_engine, target_vault, target = await _host(tmp_path, "target")
    theirs = ProjectStore(source_engine, source_vault, SettingsStore(source_engine))
    ours = ProjectStore(target_engine, target_vault, SettingsStore(target_engine))
    _ = await theirs.create(OWNER, "The site", str(folder))
    given = await ours.ensure_folder(OWNER, folder.resolve(), private=True)
    assert await ours.list(OWNER) == []

    _ = await target.import_backup(OWNER, BACKUP_SECRET, await saved(source, OWNER))

    [project] = await ours.list(OWNER)
    assert (project.id, project.name, project.one_off) == (given, "The site", False)


def test_sections_import_after_the_ones_they_require():
    order = sections()
    for entity in discover_entities():
        for needed in entity.spec.requires:
            assert order.index(needed) < order.index(entity.spec.section)


def test_markers_no_order_satisfies_are_refused_by_name():
    circle = [
        BackupSpec(section="a", requires=("b",)),
        BackupSpec(section="b", requires=("c",)),
        BackupSpec(section="c", requires=("a",)),
        BackupSpec(section="d"),
    ]
    with pytest.raises(ValueError, match="in a circle: .*a.*→"):
        _ = section_order(circle)
    with pytest.raises(ValueError, match="'a' requires typo"):
        _ = section_order([BackupSpec(section="a", requires=("typo",))])


async def test_a_circle_among_the_markers_stops_the_app_from_starting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(
        ModelRole, "__backup__", BackupSpec(section="settings", requires=("threads",))
    )
    with pytest.raises(ValueError, match="in a circle"):
        _ = await _host(tmp_path, "broken")
