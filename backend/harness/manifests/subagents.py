"""Spawned agents: the runtime behind the `agents` category's delegation tools.

A spawned agent is a hidden conversation composed by the same ``compose_turn`` as an
operator's message, so this manifest adds no engine:

- the **launcher** (``_subagents.py``), which tools resolve by its abstract type because
  turn composition sits above ``tools/``;
- the **stopper** (``_subagent_stop.py``), the operator's stop cascade and the marks a launch
  in flight reads;
- the **wake** (``_subagent_wake.py``), which carries reports and messages between the
  agents of a tree;
- the **register** (``services/subagent_store.py``), which keeps the tree's links once the
  runs are gone. At startup the wake reports the agents whose work ended with an earlier
  process.
"""

from __future__ import annotations

from datetime import UTC, datetime

from harness.manifest import (
    FeatureManifest,
    FeatureRuntime,
    HarnessContext,
)
from harness.manifests._inbox_dispatch import InboxDispatcher
from harness.manifests._subagent_stop import SubagentStopper
from harness.manifests._subagent_wake import SubagentWake
from harness.manifests._subagents import ConversationSubagents
from routes.subagents import router as subagents_router
from runs import RunRegistry
from services.subagent_store import SubagentStore
from services.subagents import SubagentLauncher, SubtreeStopper
from tools.report import report_toolset


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    records = SubagentStore(ctx.engine, ctx.vault)
    dispatcher = ctx.services.get(InboxDispatcher)
    wake = SubagentWake(ctx, records, dispatcher)
    runs = ctx.services.get(RunRegistry)
    stopper = SubagentStopper(records, wake, runs)
    launcher = ConversationSubagents(ctx, records, wake, stopper)
    opened = datetime.now(UTC)

    async def report_restart() -> None:
        # A parked agent resumes when the operator answers, and one with a report waiting is
        # woken by it, so both have to be back first.
        _ = await runs.parks_restored.wait()
        _ = await dispatcher.restored.wait()
        await wake.restarted(opened)

    _ = ctx.lifecycle.track("subagent-restart", report_restart())
    return FeatureRuntime(
        services=(records, launcher),
        # On the app too: the panel's routes read the register from `app.state`, not the
        # agent's bag.
        state={"subagent_records": records, "subagent_wake": wake},
        # Under the abstract types so `tools/subagents.py` resolves it without importing this
        # wiring layer, which sits above `tools/`.
        # The store lets `tools/workspace.py` name a sub-agent's worktree as its parent does.
        capabilities=(
            (launcher, SubagentLauncher),
            (stopper, SubtreeStopper),
            (records, SubagentStore),
        ),
        # Carries a finished report back to the launching thread.
        run_terminal_sync=(wake.observed,),
        run_terminal=(wake.settled,),
    )


MANIFEST = FeatureManifest(
    name="subagents",
    composes_turns=True,
    # A thread property under `/conversations`, reached with the grant that reads the
    # thread, so no scope of its own.
    routers=(subagents_router,),
    # Its own category so it stays out of the dormant `agents` group: a spawned agent always
    # has the tool it finishes with.
    toolsets=(("subagent", report_toolset),),
    # Launching composes a full interactive turn, so contributing features build first (as for
    # the scheduler's executor).
    after=(
        "agents",
        "inbox",
        "calendar",
        "corpus",
        "external",
        "memory",
        "notifications",
        "secret-vault",
        "skills",
        "uploads",
        "views",
        "web",
    ),
    build=_build,
)
