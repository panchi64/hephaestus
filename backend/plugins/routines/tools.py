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
from tools.failures import refused, unavailable

from .models import TaskOutput
from .scheduler import SchedulerService
from .services import RoutineStore


def routines_toolset() -> AbstractToolset[RunDeps]:
    toolset = FunctionToolset[RunDeps]()

    @toolset.tool
    async def run_now(ctx: RunContext[RunDeps], routine_id: str) -> dict[str, object]:
        """Fires an approved, switched-on routine once now, in a new thread, and returns
        at once without waiting for it to finish. Its schedule is unchanged.

        This is what running a routine means, whether the operator wants to see one run now
        or to try one they just published: it runs as its own agent and leaves its own
        record, which following its steps in this conversation does neither of.

        Args:
            routine_id: The `id` in the routine's file in `~/routines`.
        """
        store = ctx.deps.caps.get_optional(RoutineStore)
        scheduler = ctx.deps.caps.get_optional(SchedulerService)
        if store is None or scheduler is None:
            raise unavailable("routines are not available in this deployment")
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
            raise refused(f"{routine.title!r} is a draft; the operator has not approved it")
        if not routine.enabled:
            raise refused(f"{routine.title!r} is switched off")
        run_id = await scheduler.fire_now(routine.id)
        if run_id is None:
            # Switched off or deleted since it was read above.
            raise refused(
                f"{routine.title!r} was switched off or removed meanwhile, so it stayed idle"
            )
        lands = (
            "reaches the operator as a notification"
            if routine.output == TaskOutput.NOTIFICATION
            else "waits there for the operator to read"
        )
        return {
            "started": routine.title,
            "run_id": run_id,
            "result": f"it runs in its own thread, and its answer {lands}",
        }

    return toolset
