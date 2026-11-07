"""Platform settings the agent can read and, with approval, change for the operator."""

from __future__ import annotations

from harness.manifest import DormantCategory, FeatureManifest, FeatureRuntime, HarnessContext
from services.platform_settings import PlatformSettings
from services.registry import ModelRegistry
from services.reindex import EmbeddingReindexer
from services.settings_store import SettingsStore
from services.skills.platform import PlatformSkills
from tools.settings import settings_toolset


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    platform = PlatformSettings(
        ctx.services.get(ModelRegistry),
        ctx.services.get(SettingsStore),
        ctx.services.get(PlatformSkills),
        ctx.services.get_optional(EmbeddingReindexer),
    )
    return FeatureRuntime(services=(platform,), capabilities=(platform,))


MANIFEST = FeatureManifest(
    name="settings",
    after=("skills", "embedding"),
    toolsets=(("settings", settings_toolset),),
    dormant=(
        DormantCategory(
            "settings",
            "read the platform's settings, and change the model a role runs on, a chat "
            + "preference or a platform skill when the operator asks",
        ),
    ),
    build=_build,
)
