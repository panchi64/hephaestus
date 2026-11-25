"""Moving nested git repositories out of the folders conversation machines share with the
operator (``services/home/git_watch.py``)."""

from __future__ import annotations

from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from models.notification import NotificationKind
from routes.deps import OPERATOR_ID
from services.home.git_watch import NestedRepoGuard, Quarantined
from services.notifications import NotificationService
from services.projects.own_git import OWN_GITS
from services.vm import ConversationMachines


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    machines = ctx.services.get_optional(ConversationMachines)
    if machines is None:
        return FeatureRuntime()
    notifications = ctx.services.get(NotificationService)

    async def notify(moved: Quarantined) -> None:
        _ = await notifications.notify(
            OPERATOR_ID,
            NotificationKind.SYSTEM,
            "Moved a nested git repository out of a shared folder",
            f"{moved.root / moved.rel} is now at {moved.kept_at}. Move it back by hand if "
            + "you made it.",
            conversation_id=moved.key.split("/", 1)[0],
        )

    # On the volume: the records name project folders, which are sealed at rest.
    OWN_GITS.persist_at(ctx.settings.volume_dir / "own-gits.json")
    guard = NestedRepoGuard(ctx.settings.volume_dir / "quarantine", notify)
    guard.attach(machines)

    async def stop() -> None:
        await guard.stop()
        OWN_GITS.persist_at(None)

    ctx.lifecycle.on_stop("git-watch", stop)
    return FeatureRuntime(services=(guard,), capabilities=(guard,))


MANIFEST = FeatureManifest(
    name="git-watch",
    after=("notifications",),
    enabled=lambda settings: settings.vm_enabled and settings.sandbox_enabled,
    build=_build,
)
