"""The skill library (`SKILL-*`): stored Agent Skills bundles sealed at rest, a project's
own, and the platform's, shipped with the code.

Deliberately *not* a corpus source — a skill is guidance to apply, not knowledge to
retrieve. What is published is written out to ``~/skills`` in the agent's computer, where
the harness ``Skills`` capability offers it (``agent/skills.py``); the agent drafts new
ones in ``~/drafts/skills`` for the operator to publish.
"""

from __future__ import annotations

from core.api_scopes import ScopeClaim
from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from routes import skills as skills_routes
from routes.deps import OPERATOR_ID
from services.library import LibraryFolders
from services.plugins import PluginStore
from services.revisions import RevisionStore
from services.settings_store import SettingsStore
from services.skills import SkillStore
from services.skills.drafts import SkillDrafts
from services.skills.library import SkillLibrary
from services.skills.platform import PlatformSkills


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    skills = SkillStore(ctx.engine, ctx.vault, RevisionStore(ctx.engine, ctx.vault))
    platform = PlatformSkills(SettingsStore(ctx.engine))
    folders = LibraryFolders(ctx.settings.library_dir, ctx.settings.drafts_dir)
    plugins = ctx.services.get_optional(PluginStore)
    library = SkillLibrary(folders.skills, skills, platform, plugins)
    skills.on_change(library.changed)
    platform.on_change(library.changed)
    if plugins is not None:
        plugins.on_change(lambda _plugin_id: library.changed(OPERATOR_ID))
    _ = await library.refresh(OPERATOR_ID)
    ctx.lifecycle.on_stop("skill-library", library.settle)
    return FeatureRuntime(
        services=(skills, platform, folders, library),
        capabilities=(skills, platform, folders),
        state={
            "skills": skills,
            "platform_skills": platform,
            "skill_drafts": SkillDrafts(folders),
        },
    )


MANIFEST = FeatureManifest(
    name="skills",
    after=("plugins",),
    routers=(skills_routes.router,),
    api_scopes=(ScopeClaim("knowledge", ("/skills",)),),
    build=_build,
)
