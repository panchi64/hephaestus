"""The `routines` category: firing a routine now.

The agent reads every routine as a file in ``~/routines`` and drafts a new or changed one
in ``~/drafts/routines`` for the operator to publish (:mod:`.services.files`); publishing
is where its schedule and pre-authorizations are accepted.
"""

from __future__ import annotations

from pydantic_ai import AbstractToolset, FunctionToolset, ModelRetry, RunContext

from core.diagnostics import render_tool_error
from core.exceptions import NotFoundError
from tools.deps import RunDeps

from .scheduler import SchedulerService
from .services import RoutineStore

_UNAVAILABLE = "Routines are not available in this deployment."


def routines_toolset() -> AbstractToolset[RunDeps]:
    toolset = FunctionToolset[RunDeps]()

    @toolset.tool
    async def run_now(ctx: RunContext[RunDeps], routine_id: str) -> dict[str, object]:
        """Fires an approved, switched-on routine once now, in a new thread, and returns
        at once without waiting for it to finish. Its schedule is unchanged.

        Use it when the operator wants to see a routine run, or to try one they just
        published.

        Args:
            routine_id: The `id` in the routine's file in `~/routines`.
        """
        store = ctx.deps.caps.get_optional(RoutineStore)
        scheduler = ctx.deps.caps.get_optional(SchedulerService)
        if store is None or scheduler is None:
            return {"ok": False, "error": _UNAVAILABLE}
        try:
            routine = await store.get(ctx.deps.owner_id, routine_id)
        except NotFoundError:
            raise ModelRetry(
                render_tool_error(
                    f"there is no routine {routine_id!r}",
                    hints=["take the `id` from the routine's file in ~/routines"],
                )
            ) from None
        if not routine.approved:
            return {"ok": False, "error": "It is a draft; the operator has not approved it."}
        if not routine.enabled:
            return {"ok": False, "error": "It is switched off."}
        _ = await scheduler.fire_now(routine.id)
        return {"ok": True, "started": routine.title}

    return toolset
