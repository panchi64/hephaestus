"""The skills a run can load, as one catalog of names and descriptions.

The agent loads a skill through the harness ``Skills`` capability (``agent/skills.py``),
which reads ``~/skills`` and the project's skill folders itself; this catalog is what
``platform_search`` finds skills in.
"""

from __future__ import annotations

from pydantic_ai import RunContext

from services.plugins import PluginStore
from services.skills import SkillCatalogEntry, SkillStore
from services.skills.platform import PlatformSkills
from services.skills.sources import project_skills

from .deps import RunDeps
from .project_agents import project_tree


async def skill_catalog(ctx: RunContext[RunDeps]) -> list[SkillCatalogEntry]:
    """Every skill this run can load, by precedence: stored, then the platform's, then
    those published plugins contribute, then the project's. A name is listed once, from
    the source that wins it, as ``~/skills`` holds it."""
    deps = ctx.deps
    store = deps.caps.get_optional(SkillStore)
    entries = await store.catalog(deps.owner_id) if store is not None else []
    platform = deps.caps.get_optional(PlatformSkills)
    plugins = deps.caps.get_optional(PluginStore)
    root = await project_tree(ctx)
    taken = {entry.name for entry in entries}
    for source, found in (
        ("platform", await platform.enabled(deps.owner_id) if platform is not None else ()),
        ("plugin", await plugins.skills(deps.owner_id) if plugins is not None else ()),
        ("project", project_skills(root) if root is not None else ()),
    ):
        for entry in found:
            if entry.skill.name not in taken:
                taken.add(entry.skill.name)
                entries.append(
                    SkillCatalogEntry(entry.skill.name, entry.skill.description, source=source)
                )
    return entries
