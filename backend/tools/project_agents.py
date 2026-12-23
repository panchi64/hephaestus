"""The agents this run can see — built-ins, the project's own files, and stored agents.

Read where the model is deciding: inside ``get_tools``, on every model request of the turn.
So it is cached per run, which also keeps an agent file edited mid-turn from rewriting the
launch tool's description under the turn's own prefix cache; the next turn re-reads.

A project's files are read from the thread's tree without resolving its workspace, so
describing a tool never takes the project's checkout or creates a worktree.
"""

from __future__ import annotations

from pathlib import Path

from pydantic_ai import RunContext

from core.bounded import BoundedDict
from core.exceptions import NotFoundError
from services.agents import (
    BUILTIN,
    AgentCatalog,
    AgentDefinition,
    delegable,
    merged_roster,
    project_agents,
)
from services.projects import ProjectStore, WorktreeManager
from services.projects.tree import thread_tree

from .deps import RunDeps

#: How many runs' catalogs are held at once, sized for the runs executing concurrently.
MAX_CATALOGS = 32

catalogs: BoundedDict[str, dict[str, AgentDefinition]] = BoundedDict(
    MAX_CATALOGS, refresh_on_read=True
)


async def run_roster(ctx: RunContext[RunDeps]) -> dict[str, AgentDefinition]:
    """Every agent this run may delegate to, by name."""
    return delegable(await run_catalog(ctx))


async def run_catalog(ctx: RunContext[RunDeps]) -> dict[str, AgentDefinition]:
    """Every published agent this run can see, by name."""
    run_id = ctx.deps.run.id
    cached = catalogs.get(run_id)
    if cached is None:
        cached = catalogs[run_id] = await _resolve(ctx)
    return cached


async def _resolve(ctx: RunContext[RunDeps]) -> dict[str, AgentDefinition]:
    root = await project_tree(ctx)
    catalog = ctx.deps.caps.get_optional(AgentCatalog)
    if catalog is None:
        return merged_roster(BUILTIN, project_agents(root) if root is not None else ())
    return await catalog.agents(ctx.deps.owner_id, project_root=root)


async def project_tree(ctx: RunContext[RunDeps]) -> Path | None:
    """The project tree this run works in, without resolving (and so holding) it."""
    deps = ctx.deps
    if deps.project_id is None:
        return None
    if deps.workspace is not None:
        return deps.workspace.root
    projects = deps.caps.get_optional(ProjectStore)
    if projects is None:
        return None
    try:
        project = await projects.get(deps.owner_id, deps.project_id)
    except NotFoundError:
        return None
    root = Path(project.root_path)
    worktrees = deps.caps.get_optional(WorktreeManager)
    if worktrees is None:
        return root
    return await thread_tree(
        root, worktrees.path_for(deps.project_id), deps.worktree, deps.conversation_id
    )
