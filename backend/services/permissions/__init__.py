"""The permission axis: the three levels (:mod:`levels`) and what each does with a
deferred call (:mod:`decide`). Imported through the package, so a caller names one home
for all of it."""

from services.permissions.decide import AUTO_KEY, Decision, ask_reason, blocked_message, decide
from services.permissions.levels import (
    ACTING_PERMISSIONS,
    COORDINATION_TOOLS,
    DEFAULT_PERMISSION,
    LEVEL_EXEMPT_TOOLS,
    OPERATOR_ONLY_TOOLS,
    PERMISSION_LADDER,
    PERMISSION_LEVELS,
    PERMISSIONS,
    PLANNING_TOOLS,
    STRICTEST_PERMISSION,
    PermissionLevel,
    PermissionSpec,
    asks,
    permission_level,
    permission_spec,
    stricter_permission,
    tools_withheld,
    withheld,
)

__all__ = [
    "ACTING_PERMISSIONS",
    "AUTO_KEY",
    "COORDINATION_TOOLS",
    "DEFAULT_PERMISSION",
    "LEVEL_EXEMPT_TOOLS",
    "OPERATOR_ONLY_TOOLS",
    "PERMISSIONS",
    "PERMISSION_LADDER",
    "PERMISSION_LEVELS",
    "PLANNING_TOOLS",
    "STRICTEST_PERMISSION",
    "Decision",
    "PermissionLevel",
    "PermissionSpec",
    "ask_reason",
    "asks",
    "blocked_message",
    "decide",
    "permission_level",
    "permission_spec",
    "stricter_permission",
    "tools_withheld",
    "withheld",
]
