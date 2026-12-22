"""Telling a thread that a background command it started has ended
(``services/vm/command_watch.py``)."""

from __future__ import annotations

from core.parts import COMMAND_FINISHED_TOPIC
from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from harness.manifests._inbox_dispatch import InboxDispatcher
from runs import RunRegistry
from services.conversations import ConversationStore
from services.private_area import PrivateArea
from services.subagent_store import SubagentStore
from services.vm import CommandWatch, ConversationMachines


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    runs = ctx.services.get(RunRegistry)
    conversations = ctx.services.get(ConversationStore)
    records = ctx.services.get(SubagentStore)
    dispatcher = ctx.services.get(InboxDispatcher)
    private = ctx.services.get_optional(PrivateArea)

    async def announce(owner_id: str, conversation_id: str, text: str, *, wake: bool) -> None:
        spawned = await records.by_child(conversation_id) is not None
        # A deleted thread's inbox must not be made again.
        if await conversations.get_summary(conversation_id, owner_id) is None:
            return
        # A spawned agent with no run has filed its report, so nothing would read it.
        if spawned and runs.active_run_for(conversation_id, owner_id) is None:
            return
        _ = runs.inbox(conversation_id, owner_id).enqueue(
            text, source="system", notice=COMMAND_FINISHED_TOPIC
        )
        if not wake or spawned:
            return
        # No turn starts on a private thread while its area is locked.
        if (
            private is not None
            and not private.is_unlocked()
            and await private.is_private(conversation_id)
        ):
            return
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
