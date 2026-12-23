"""The run-terminal dispatch point — features compose the policy, the substrate
stays feature-free.

``runs/`` only knows it holds an optional ``on_terminal`` callback; this dispatcher
is what the app injects there. Features contribute hooks through their manifests
instead of the lifespan hardcoding every feature's terminal behavior in one
closure:

- a **sync hook** runs inline in the terminal transition, for bookkeeping that must
  be observable before anything else reacts (resolving a waiter future another
  request is awaiting);
- an **async hook** runs as a background task — tracked in ``tasks`` so shutdown
  can drain them before the stores they read stop — and receives ``watched``,
  whether anyone was subscribed to the run's stream at the moment it settled
  (captured synchronously here, because reading it later would race the stream's
  own subscriber cleanup).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from core.callbacks import AsyncCallbacks, Callbacks
from core.tasks import TaskSet

if TYPE_CHECKING:
    from runs import Run

logger = logging.getLogger(__name__)

type SyncRunTerminalHook = Callable[["Run"], None]
type RunTerminalHook = Callable[["Run", bool], Awaitable[None]]


def _named(run: Run) -> str:
    return f"run {run.id}"


class RunTerminalDispatcher:
    """Fans one terminal transition out to every registered hook, each isolated —
    one feature's failure never suppresses another's."""

    def __init__(self) -> None:
        #: Also reachable as ``app.state.run_terminal_tasks``.
        self.tasks: TaskSet = TaskSet("run-terminal")
        self._sync: Callbacks[Run] = Callbacks("run-terminal sync hooks", describe=_named)
        self._async: AsyncCallbacks[Run, bool] = AsyncCallbacks("run-terminal hooks")

    def add_sync(self, hook: SyncRunTerminalHook) -> None:
        self._sync.add(hook)

    def add(self, hook: RunTerminalHook) -> None:
        self._async.add(hook)

    def __call__(self, run: Run) -> None:
        self._sync.fire(run)
        watched = run.stream.watcher_count > 0
        for hook in self._async:
            _ = self.tasks.spawn(self._invoke(hook, run, watched))

    async def _invoke(
        self, hook: Callable[[Run, bool], Awaitable[object]], run: Run, watched: bool
    ) -> None:
        try:
            _ = await hook(run, watched)
        except Exception:
            logger.exception("run-terminal: hook failed for run %s", run.id)

    async def drain(self) -> None:
        """Let every in-flight terminal task finish, then cancel what is left: a sub-agent's
        report must reach its parent's inbox, and nothing may read a closed store."""
        await self.tasks.stop()
