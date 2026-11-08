"""Cross-chat search — hybrid recall over the operator's other conversations plus a
transcript read, reached by the agent through ``platform_search`` — and each session
folder's transcript, rewritten as a turn ends."""

from __future__ import annotations

from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from harness.manifests._subagents import SUBAGENT_KIND
from runs import Run
from runs.lanes import RUN_KINDS
from services.conversation_search import ConversationSearch
from services.conversations import ConversationStore
from services.embeddings import RegistryEmbedder
from services.home.scratch import ScratchDirs
from services.home.transcripts import write_transcript


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    search = ConversationSearch(
        ctx.engine,
        ctx.vault,
        ctx.services.get(RegistryEmbedder),
        ctx.services.get(ConversationStore),
    )
    scratch = ctx.services.get_optional(ScratchDirs)

    async def project_transcript(run: Run, _watched: bool) -> None:
        kind = RUN_KINDS.get(run.kind)
        # A sub-agent works in its parent's session folder, so it has none of its own.
        if scratch is None or run.conversation_id is None or kind is None:
            return
        if kind.chat_turn and run.kind != SUBAGENT_KIND:
            await write_transcript(search, scratch, run.owner_id, run.conversation_id)

    return FeatureRuntime(
        services=(search,),
        capabilities=(search,),
        state={"conversation_search": search},
        run_terminal=(project_transcript,),
    )


MANIFEST = FeatureManifest(
    name="conversation-search",
    build=_build,
)
