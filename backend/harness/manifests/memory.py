"""Long-term memory (`MEM-*`) — files at ``~/memory``, with hybrid recall over a sealed index.

Embeds via the shared registry embedder; degrades to keyword recall when no
embedding endpoint is configured.
"""

from __future__ import annotations

from core.api_scopes import ScopeClaim
from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from routes import memory as memory_routes
from services.embeddings import RegistryEmbedder
from services.memory import MemoryStore
from services.memory_files import MemoryFolder
from tools.memory import memory_catalog_instructions, memory_recall_context


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    memory = MemoryStore(
        ctx.engine,
        ctx.vault,
        ctx.services.get(RegistryEmbedder),
        MemoryFolder(ctx.settings.memory_dir),
    )
    return FeatureRuntime(services=(memory,), capabilities=(memory,), state={"memory": memory})


MANIFEST = FeatureManifest(
    name="memory",
    routers=(memory_routes.router,),
    api_scopes=(ScopeClaim("memory", ("/memory",)),),
    # Every turn carries the agent's index and the pinned memories' descriptions.
    instructions=(memory_catalog_instructions,),
    # What the operator's message recalls rides the tail of their prompt.
    prompt_context=(memory_recall_context,),
    build=_build,
)
