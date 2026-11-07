"""The agent's view of platform settings: what it reads, and a batch applied or refused whole."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import JsonValue
from pydantic_ai import FunctionToolset

from core.db import init_db, make_engine
from core.exceptions import InvalidInputError
from core.vault import Vault
from services.platform_settings import PlatformSettings, SettingChange
from services.registry import ModelRegistry
from services.settings_store import SettingsStore, get_inactivity_timeout, get_subagent_limit
from services.skills.bundle import parse_skill_md
from services.skills.platform import PlatformSkills
from services.skills.sources import DiskSkill
from tools.settings import settings_toolset

OWNER = "operator"


def _skill(name: str) -> DiskSkill:
    return DiskSkill(skill=parse_skill_md(f"---\nname: {name}\ndescription: d\n---\nbody\n"))


async def _platform(tmp_path: Path) -> tuple[PlatformSettings, ModelRegistry, SettingsStore]:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    models = ModelRegistry(engine, vault)
    settings = SettingsStore(engine)
    skills = PlatformSkills(settings, lambda: (_skill("research"),))
    return PlatformSettings(models, settings, skills), models, settings


def _change(key: str, value: JsonValue) -> SettingChange:
    return SettingChange(key=key, value=value)


async def test_a_batch_rebinds_a_role_and_tunes_a_preference(tmp_path: Path):
    platform, models, settings = await _platform(tmp_path)
    fast = await models.create_endpoint(OWNER, name="fast", base_url="http://fast.invalid/v1")

    written = await platform.apply(
        OWNER,
        [
            _change("model.utility", {"endpoint_ids": [fast.id], "model": "small"}),
            _change("chat.inactivity_timeout_s", 90),
            _change("skill.research", False),
        ],
    )

    assert written == ["model.utility", "chat.inactivity_timeout_s", "skill.research"]
    assert await models.get_role_binding(OWNER, "utility") == ([fast.id], "small")
    assert await get_inactivity_timeout(settings, OWNER) == 90
    snapshot = await platform.read(OWNER)
    assert snapshot["skills"] == {"research": False}


def test_only_reading_runs_without_the_operator():
    toolset = settings_toolset()
    assert isinstance(toolset, FunctionToolset)
    approvals = {name: tool.requires_approval for name, tool in toolset.tools.items()}
    assert approvals == {"read": False, "change": True}


@pytest.mark.parametrize(
    "bad",
    [
        _change("model.utility", {"endpoint_ids": ["missing"]}),
        _change("model.nobody", {"endpoint_ids": []}),
        _change("chat.not_a_preference", 1),
        _change("chat.inactivity_timeout_s", -5),
        _change("chat.first_token_timeout_s", None),
        _change("skill.unknown", True),
        _change("vault.password", "x"),
    ],
)
async def test_a_bad_change_refuses_the_whole_batch(tmp_path: Path, bad: SettingChange):
    platform, _models, settings = await _platform(tmp_path)

    with pytest.raises(InvalidInputError):
        _ = await platform.apply(OWNER, [_change("chat.inactivity_timeout_s", 90), bad])

    assert await get_inactivity_timeout(settings, OWNER) != 90


async def test_a_refusal_names_the_field_it_rejects(tmp_path: Path):
    platform, _models, _settings = await _platform(tmp_path)

    with pytest.raises(InvalidInputError, match="chat.context_warn_threshold"):
        _ = await platform.apply(
            OWNER,
            [_change("chat.context_warn_threshold", 1.5), _change("chat.inactivity_timeout_s", 9)],
        )


async def test_null_lifts_the_subagent_cap(tmp_path: Path):
    platform, _models, settings = await _platform(tmp_path)
    _ = await platform.apply(OWNER, [_change("chat.subagent_max_concurrent", 2)])

    _ = await platform.apply(OWNER, [_change("chat.subagent_max_concurrent", None)])

    assert await get_subagent_limit(settings, OWNER) is None
