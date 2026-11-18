"""Skills, as the harness ``Skills`` capability reads them from the run's home.

What is published is written to the library folder whenever it changes
(``services/skills/library.py``), which is ``~/skills`` (read-only) in every home; it comes
first. Then, in a thread working in its
project's checkout, the project's own ``.claude/skills`` and ``.agents/skills``. A name is
kept from the first folder that has it. A session folder is never read for skills: a skill
there would reach the model without the operator publishing it. A worktree thread reads
``~/skills`` alone, since reading its project would open the worktree before any tool did.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import override

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.workspaces import WorkspaceUnavailableError
from pydantic_ai_harness import Skills

from services.home.paths import PROJECT_SKILL_DIRS, SKILLS, Place
from services.library import LibraryFolders
from services.projects.store import ProjectStore
from services.projects.worktree import WorktreeBusyError
from tools.deps import RunDeps
from tools.home import resolve_run_home
from tools.standing_files import set_aside_skills


async def skill_directories(deps: RunDeps) -> list[str]:
    """The skill folders this run reads, in precedence order."""
    directories = [SKILLS.path] if deps.caps.get_optional(LibraryFolders) is not None else []
    projects = deps.caps.get_optional(ProjectStore)
    if deps.project_id and not deps.worktree and projects is not None:
        slug = (await projects.slugs(deps.owner_id)).get(deps.project_id)
        if slug:
            root = Place("projects", slug).path
            directories.extend(f"{root}/{rel}" for rel in PROJECT_SKILL_DIRS)
    return directories


async def _set_aside(deps: RunDeps) -> list[str]:
    """Project skills whose `SKILL.md` a command left, offered again once an approved write
    or the operator replaces it (``tools/standing_files.py``)."""
    if not deps.project_id or deps.worktree:
        return []
    try:
        home = await resolve_run_home(deps)
    except WorktreeBusyError:
        return []
    return await set_aside_skills(deps, home) if home is not None else []


@dataclass
class HomeSkills(AbstractCapability[RunDeps]):
    """Offers each skill in the run's skill folders, loaded with ``load_capability``."""

    @override
    async def for_run(self, ctx: RunContext[RunDeps]) -> AbstractCapability[RunDeps]:
        directories = await skill_directories(ctx.deps)
        if not directories:
            return self
        skills = Skills[RunDeps](
            directories,
            exclude=await _set_aside(ctx.deps),
            missing_directories="skip",
            duplicate_names="keep_first",
            unknown_names="skip",
        )
        try:
            return await skills.for_run(ctx)
        except WorkspaceUnavailableError:
            return self
