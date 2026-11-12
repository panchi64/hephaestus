"""The routines the platform ships, added once, enabled, to every operator's routines.

Each is added the first time the routines start with the vault open and is then the
operator's like any other: one they delete stays deleted.
"""

from __future__ import annotations

from models.calendar import DEFAULT_TIMEZONE
from services.settings_store import SettingsStore

from ..models import TaskOutput
from ..prompts import MEMORY_TIDY_PROMPT
from .schedule import parse_schedule
from .store import RoutineStore

#: The setting that records the built-in routines were added.
ADDED_KEY = "routines.builtin_added"


async def add_builtin_routines(store: RoutineStore, settings: SettingsStore, owner_id: str) -> None:
    """Add the built-in routines to ``owner_id``'s, unless they were added before."""
    if await settings.get(owner_id, ADDED_KEY) == "true":
        return
    _ = await store.create(
        owner_id,
        {
            "title": "Tidy memory",
            "prompt": MEMORY_TIDY_PROMPT,
            "schedule": parse_schedule("cron 0 9 * * 1", DEFAULT_TIMEZONE),
            "output": TaskOutput.NOTIFICATION.value,
        },
        approved=True,
    )
    await settings.set(owner_id, ADDED_KEY, "true")
