"""Telling a thread that a background command it started has ended
(``services/vm/command_watch.py``)."""

from __future__ import annotations

from core.parts import COMMAND_FINISHED_TOPIC
from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from harness.manifests._inbox_dispatch import InboxDispatcher
from runs import RunRegistry
from services.conversations import ConversationStore
from services.subagent_store import SubagentStore
from services.vm import CommandWatch, ConversationMachines


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    runs = ctx.services.get(RunRegistry)
    conversations = ctx.services.get(ConversationStore)
    records = ctx.services.get(SubagentStore)
    dispatcher = ctx.services.get(InboxDispatcher)

    async def announce(owner_id: str, conversation_id: str, text: str, *, wake: bool) -> None:
        # A deleted thread's inbox must not be made again.
        if await conversations.get_summary(conversation_id, owner_id) is None:
            return
        row = await records.by_child(conversation_id)
        # One still `running` with no run waits on its own agents, and may need the result.
        waiting = row is None or (row.status == "running" and wake)
        if not waiting and runs.active_run_for(conversation_id, owner_id) is None:
            return
        _ = runs.inbox(conversation_id, owner_id).enqueue(
            text, source="system", notice=COMMAND_FINISHED_TOPIC
        )
        if wake:
            await dispatcher.dispatch(owner_id, conversation_id)

    watch = CommandWatch(announce, ctx.services.get_optional(ConversationMachines))
    await ctx.lifecycle.start("command-watch", start=watch.start, stop=watch.stop)
    return FeatureRuntime(services=(watch,), capabilities=(watch,))


MANIFEST = FeatureManifest(
    name="command-watch",
    composes_turns=True,
    after=("inbox", "subagents"),
    build=_build,
)
