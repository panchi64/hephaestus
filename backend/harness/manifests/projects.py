"""Projects — the operator's working directories, and the scope the app filters by.

The store is exported as both a service (the worktree layer and the scoped list queries
resolve it) and a capability (the `project` tools read it). The `WorktreeManager` and the
checkout holders go out the same way, because the workspace resolver runs *inside* a run
and reaches them through the bag like any other capability.

The host surface (`/host`) rides along here: it is stateless and owns no service, and
Projects is what both halves of it are about — naming an absolute directory on the
operator's own machine, and opening a file back out of one of them.
"""

from __future__ import annotations

from pathlib import Path

from core.api_scopes import ScopeClaim
from core.vault import Vault
from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from routes import changes as change_routes
from routes import host as host_routes
from routes import projects as project_routes
from routes import put_back as put_back_routes
from routes import thread_folders as folder_routes
from routes import worktrees as worktree_routes
from routes.deps import OPERATOR_ID
from runs import Run, RunRegistry
from services.home.changes import ThreadChanges
from services.home.checkpoints import Checkpoints, PrivateStores
from services.home.command_changes import CommandBaselines
from services.home.leases import WriteLeases
from services.home.reads import FileReads
from services.home.thread_folders import FOLDER_NOTICE, ThreadFolders
from services.projects import ProjectStore, WorktreeManager
from services.projects.legacy_branches import rename_legacy_branches
from services.settings_store import SettingsStore
from tools.briefing import project_instructions
from tools.projects import project_toolset, projects_context


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    store = ProjectStore(
        ctx.engine, ctx.vault, ctx.services.get(SettingsStore), data_dir=ctx.settings.data_dir
    )
    # From `ctx.settings`, never `get_settings()`: this app has its own Settings (a test
    # app's are a throwaway temp dir), and reading the process-global here had every test
    # cutting real worktrees into the operator's own home directory.
    worktrees = WorktreeManager(ctx.settings.worktrees_dir)
    leases = WriteLeases(ctx.engine, ttl_s=ctx.settings.approval_grant_ttl_s)
    folders = ThreadFolders(ctx.engine, store, leases)
    changes = ThreadChanges(ctx.engine, ctx.vault)
    checkpoints = Checkpoints(
        ctx.settings.volume_dir / "checkpoints",
        private=PrivateStores(ctx.settings.private_volume_dir, ctx.settings.private_sessions_dir),
    )
    runs = ctx.services.get(RunRegistry)
    reads = FileReads()
    baselines = CommandBaselines()

    def turn_ended(run: Run) -> None:
        checkpoints.mark_ended(run.id)
        # The next turn's prompt lists the folders, so a notice this one didn't reach would
        # only start a turn to say so.
        if run.conversation_id is not None:
            inbox = runs.inbox(run.conversation_id, run.owner_id)
            for message in inbox.messages:
                if message.notice == FOLDER_NOTICE:
                    _ = inbox.withdraw(message.id)

    async def finish_turn(run: Run, _watched: bool) -> None:
        await checkpoints.finish(run.id)

    _ = ctx.lifecycle.track("projects.legacy_branches", _rename_branches(store, ctx.vault))
    _ = ctx.lifecycle.track("projects.orphan_snapshots", checkpoints.drop_orphans())
    return FeatureRuntime(
        services=(store, worktrees, leases, folders, changes, checkpoints, reads, baselines),
        capabilities=(store, worktrees, leases, folders, changes, checkpoints, reads, baselines),
        state={"projects": store, "worktrees": worktrees},
        # Marked inline, before the run's stream closes: a put-back sent the moment the
        # stream ends then takes the snapshot `finish_turn` has not reached yet.
        run_terminal_sync=(turn_ended,),
        run_terminal=(finish_turn,),
    )


async def _rename_branches(store: ProjectStore, vault: Vault) -> None:
    """Project paths are sealed, so this waits for the vault."""
    _ = await vault.unlocked_event.wait()
    for project in await store.list(OPERATOR_ID, include_archived=True):
        _ = await rename_legacy_branches(Path(project.root_path))


MANIFEST = FeatureManifest(
    name="projects",
    routers=(
        project_routes.router,
        worktree_routes.router,
        host_routes.router,
        change_routes.router,
        put_back_routes.router,
        folder_routes.router,
    ),
    # `/host` and the folder routes' `/operator` are deliberately unclaimed: opening a dialog
    # on the operator's machine, launching an application there, or handing a thread any
    # folder of it is not something an inbound token should be able to do.
    api_scopes=(ScopeClaim("projects", ("/projects", "/worktrees")),),
    toolsets=(("project", project_toolset),),
    instructions=(project_instructions,),
    prompt_context=(projects_context,),
    build=_build,
)
