"""Deleting conversations: the thread and everything every other feature keeps for it."""

from __future__ import annotations

from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from harness.manifests._inbox_dispatch import InboxDispatcher
from runs import RunRegistry
from services.artifacts import ArtifactStore
from services.browser import BrowserSessionManager
from services.conversations import ConversationStore
from services.conversations.teardown import ConversationTeardown
from services.egress import EgressPolicy
from services.home.changes import ThreadChanges
from services.home.checkpoints import Checkpoints
from services.home.command_changes import CommandBaselines
from services.home.git_watch import NestedRepoGuard
from services.home.scratch import ScratchDirs
from services.home.thread_folders import ThreadFolders
from services.notifications import NotificationService
from services.plan_mode import PlanMode
from services.private_uploads import UploadPrivacy
from services.projects import ProjectStore, WorktreeManager
from services.subagent_store import SubagentStore
from services.task_list import ConversationTasks
from services.traces import TraceStore
from services.uploads import UploadStore
from services.vm import ConversationMachines
from services.vm.egress import EgressGate
from services.workspace_history import WorkspaceHistoryStore


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    services = ctx.services
    teardown = ConversationTeardown(
        store=services.get(ConversationStore),
        registry=services.get(RunRegistry),
        uploads=services.get(UploadStore),
        upload_privacy=services.get(UploadPrivacy),
        notifications=services.get(NotificationService),
        workspace_history=services.get(WorkspaceHistoryStore),
        artifacts=services.get(ArtifactStore),
        conversation_tasks=services.get(ConversationTasks),
        plan_mode=services.get(PlanMode),
        traces=services.get(TraceStore),
        projects=services.get(ProjectStore),
        worktrees=services.get(WorktreeManager),
        egress=services.get(EgressPolicy),
        subagent_records=services.get_optional(SubagentStore),
        changes=services.get_optional(ThreadChanges),
        checkpoints=services.get_optional(Checkpoints),
        inbox_dispatcher=services.get_optional(InboxDispatcher),
        sandbox=services.get_optional(ScratchDirs),
        browser=services.get_optional(BrowserSessionManager),
        machines=services.get_optional(ConversationMachines),
    )
    baselines = services.get_optional(CommandBaselines)
    if baselines is not None:
        teardown.on_deleted(baselines.threads_deleted)
    folders = services.get_optional(ThreadFolders)
    if folders is not None:
        teardown.on_deleted(folders.threads_deleted)
    dispatcher = services.get_optional(InboxDispatcher)
    if dispatcher is not None:
        teardown.on_deleted(dispatcher.threads_deleted)
    guard = services.get_optional(NestedRepoGuard)
    if guard is not None:
        teardown.on_purged(guard.threads_deleted)
    gate = ctx.capabilities.get_optional(EgressGate)
    if gate is not None:
        teardown.on_purged(gate.threads_deleted)
    return FeatureRuntime(services=(teardown,), state={"conversation_teardown": teardown})


MANIFEST = FeatureManifest(
    name="conversation-teardown",
    after=(
        "browser",
        "git-watch",
        "inbox",
        "notifications",
        "projects",
        "subagents",
        "uploads",
        "views",
    ),
    build=_build,
)
