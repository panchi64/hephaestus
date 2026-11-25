"""The three levels a thread runs at, and what each does with a tool's reach.

- **Plan** reads only. Every tool that changes something is withheld from the catalog, so
  a model that decides otherwise has nothing to call; the turn ends in a plan the operator
  approves (``plan_submit``).
- **Auto**, the default, runs everything inside the agent's computer and asks before an
  exit (``services/exits.py``). A standing grant for the conversation answers a repeat.
- **Full** asks before nothing. It removes the asking, not the VM: commands still run in
  it, held to its mounts and allowlist.

Two sets cross every level. The task list and the plan tools are offered even at Plan,
since a read-only turn ends by submitting a plan (:data:`PLANNING_TOOLS`); spawning and
messaging within a delegation tree are too, since a spawned agent runs at the stricter of
its spawner's level and its own (:data:`COORDINATION_TOOLS`). A plan approval raises the
level, so only the operator answers one, at every level (:data:`OPERATOR_ONLY_TOOLS`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from prompts.levels import AUTO_LEVEL, FULL_LEVEL, PLAN_LEVEL
from services.exits import Reach, classified_names, reach_of

#: The stored vocabulary: a plain string on the conversation row.
type PermissionLevel = Literal["plan", "auto", "full"]

#: The three in the order they are offered, strictest first.
PERMISSION_LADDER: tuple[PermissionLevel, ...] = ("plan", "auto", "full")
PERMISSION_LEVELS: frozenset[str] = frozenset(PERMISSION_LADDER)

DEFAULT_PERMISSION: PermissionLevel = "auto"
#: Where an unreadable stored value lands: the level that changes nothing.
STRICTEST_PERMISSION: PermissionLevel = "plan"

#: Names from before the three levels, which a parked run or an agent definition may hold.
_RENAMED: Mapping[str, PermissionLevel] = {"manual": "auto", "edit": "auto", "yolo": "full"}


@dataclass(frozen=True)
class PermissionSpec:
    level: PermissionLevel
    #: The prompt fragment this level adds.
    instructions: str


PERMISSIONS: Mapping[PermissionLevel, PermissionSpec] = {
    "plan": PermissionSpec("plan", PLAN_LEVEL),
    "auto": PermissionSpec("auto", AUTO_LEVEL),
    "full": PermissionSpec("full", FULL_LEVEL),
}

#: The levels that may change something.
ACTING_PERMISSIONS: frozenset[PermissionLevel] = frozenset({"auto", "full"})

#: The file tools that write the plan; at Plan they write ``~/session/plan.md`` alone
#: (``tools/files.py``).
PLAN_FILE_TOOLS = frozenset({"files_write_file", "files_edit_file"})
#: The task list and the plan tools, offered at every level.
PLANNING_TOOLS = frozenset({"plan_enter", "plan_submit", "tasks_write"}) | PLAN_FILE_TOOLS
#: Spawning and messaging within a delegation tree, offered at every level.
COORDINATION_TOOLS = frozenset({"agents_spawn", "agents_message"})
#: Tools whose deferred call only the operator answers: approving a plan raises the level.
OPERATOR_ONLY_TOOLS = frozenset({"plan_submit"})
LEVEL_EXEMPT_TOOLS = PLANNING_TOOLS | COORDINATION_TOOLS


def permission_level(level: str) -> PermissionLevel:
    """A stored level, with a pre-rename name translated and anything unknown read as Plan,
    so a corrupt value leaves a thread that can only look."""
    for known in PERMISSION_LADDER:
        if level == known:
            return known
    return _RENAMED.get(level, STRICTEST_PERMISSION)


def permission_spec(level: str) -> PermissionSpec:
    return PERMISSIONS[permission_level(level)]


def stricter_permission(a: str, b: str) -> PermissionLevel:
    """Whichever of ``a`` and ``b`` permits less: a thread opened from inside another must
    never be able to do more than the one that opened it. A tie resolves to ``a``."""
    first, second = permission_level(a), permission_level(b)
    return min((first, second), key=PERMISSION_LADDER.index)


def withheld(level: str, tool: str, *, declared: Reach | None = None) -> bool:
    """Whether ``level`` keeps ``tool`` out of the catalog: Plan, for anything that is not
    a read. ``declared`` is the reach the toolset stated, which wins over the name table.
    An ``external_`` tool is never withheld; at Plan it asks instead (:func:`asks`)."""
    if tool in LEVEL_EXEMPT_TOOLS or permission_level(level) != "plan":
        return False
    reach = declared or reach_of(tool)
    return reach is not None and reach is not Reach.READ


def asks(level: str, tool: str, *, declared: Reach | None = None) -> bool:
    """Whether every call to ``tool`` at ``level`` is deferred before it runs: an exit at
    Auto; at Plan anything but a read, which the decision then refuses or, for an
    ``external_`` tool that can't be known to only read, puts to the operator. This is
    what stops a tool the catalog couldn't withhold by name (one whose reach only its own
    metadata states). A trusted external tool at Auto is the trust list's to answer."""
    if tool in LEVEL_EXEMPT_TOOLS:
        return False
    reach = declared or reach_of(tool)
    match permission_level(level):
        case "plan":
            return reach is not Reach.READ
        case "auto":
            return reach is Reach.EXIT
        case "full":
            return False


def tools_withheld(level: str) -> frozenset[str]:
    """Every classified tool ``level`` keeps out of the catalog: the set form of
    :func:`withheld`, for the caller narrowing a whole catalog."""
    if permission_level(level) != "plan":
        return frozenset()
    names = classified_names()
    return (names[Reach.INSIDE] | names[Reach.EXIT]) - LEVEL_EXEMPT_TOOLS
