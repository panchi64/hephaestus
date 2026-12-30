"""Giving memory back while this computer is short of it."""

from __future__ import annotations

from core.periodic import PeriodicTask
from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from models.notification import NotificationKind
from routes.deps import OPERATOR_ID
from runs.governor import Governor
from services.host_relief import RELIEF_INTERVAL_S, HostRelief
from services.notifications import NotificationService
from services.vm import ConversationMachines


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    notifications = ctx.services.get(NotificationService)

    async def notify(title: str, body: str) -> None:
        _ = await notifications.notify(OPERATOR_ID, NotificationKind.SYSTEM, title, body)

    relief = HostRelief(
        ctx.services.get(Governor), ctx.services.get_optional(ConversationMachines), notify
    )
    watch = PeriodicTask("host-relief", interval_s=RELIEF_INTERVAL_S, work=relief.step)
    await ctx.lifecycle.start("host-relief", start=watch.start, stop=watch.stop)
    return FeatureRuntime()


MANIFEST = FeatureManifest(name="host-relief", after=("notifications",), build=_build)
