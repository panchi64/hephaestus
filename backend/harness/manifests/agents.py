"""Agents — custom agents the operator writes, and the catalog every thread and launch
resolves an agent through (built-ins, the project's files, stored agents).

The published stored agents are written out to ``~/agents``; the agent drafts new ones in
``~/drafts/agents`` for the operator to publish.
"""

from __future__ import annotations

from core.api_scopes import ScopeClaim
from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from routes import agent_models as agent_models_routes
from routes import agents as agents_routes
from routes.deps import OPERATOR_ID
from services.agent_models import AgentModels
from services.agents import AgentCatalog, AgentStore
from services.agents.drafts import AgentDrafts, agent_library
from services.library import LibraryFolders
from services.revisions import RevisionStore
from services.settings_store import SettingsStore
from tools.agents import agents_toolset


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    store = AgentStore(ctx.engine, ctx.vault, RevisionStore(ctx.engine, ctx.vault))
    models = AgentModels(ctx.services.get(SettingsStore))
    catalog = AgentCatalog(store, models)
    folders = LibraryFolders(ctx.settings.library_dir, ctx.settings.drafts_dir)
    library = agent_library(folders.agents, store)
    store.on_change(library.changed)
    await library.refresh(OPERATOR_ID)
    ctx.lifecycle.on_stop("agent-library", library.settle)
    return FeatureRuntime(
        services=(store, catalog, models),
        capabilities=(store, catalog, models),
        state={
            "agents": catalog,
            "agent_store": store,
            "agent_models": models,
            "agent_drafts": AgentDrafts(folders),
        },
    )


MANIFEST = FeatureManifest(
    name="agents",
    routers=(agents_routes.router, agent_models_routes.router),
    # Beside skills: both are instructions the operator writes for the model to follow.
    api_scopes=(ScopeClaim("knowledge", ("/agents",)),),
    toolsets=(("agents", agents_toolset),),
    build=_build,
)
