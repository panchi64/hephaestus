"""What becomes of a tool call the model made that was deferred before it ran.

A call is deferred because the level asks about its tool (an exit at Auto, an external
tool at Plan; ``levels.asks``), or because the tool stopped itself for a reason its
arguments showed. Either way the rule is the same:

- a call only the operator answers (a plan approval, or a once-only call) asks, at every
  level, unless Plan refuses the tool outright;
- Plan refuses what it withholds;
- Full runs the rest;
- Auto runs a read and asks about the rest, where a standing grant for the conversation
  may answer (``approval_grants``).
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from core.diagnostics import render_denial
from services.exits import Reach, exit_reason, is_once, once_reason, reach_of

from .levels import OPERATOR_ONLY_TOOLS, asks, permission_level, permission_spec, withheld

#: The deferral metadata key an asked call's reason is written under.
AUTO_KEY = "auto"


class Decision(StrEnum):
    #: Run it, with no operator round-trip.
    ALLOW = "allow"
    #: Park the run and put the call in front of the operator, unless a grant answers.
    ASK = "ask"
    #: Refuse it and tell the model why (:func:`blocked_message`).
    BLOCK = "block"


def decide(level: str, tool: str, metadata: Mapping[str, object] | None = None) -> Decision:
    """Rule on one deferred call to ``tool`` at ``level``; ``metadata`` is the deferral's.
    Pure and total: an unknown level reads as Plan and an unknown tool as an exit.

    A read that stopped itself (a global recall) runs at Auto: only exits ask there."""
    if withheld(level, tool):
        return Decision.BLOCK
    if tool in OPERATOR_ONLY_TOOLS or is_once(metadata):
        return Decision.ASK
    match permission_level(level):
        case "full":
            return Decision.ALLOW
        case "auto" if reach_of(tool) is Reach.READ:
            return Decision.ALLOW
        case _:
            return Decision.ASK


def ask_reason(level: str, tool: str, metadata: Mapping[str, object] | None) -> str | None:
    """Why a call asks, as a clause the operator's card reads after "asked because", or
    None when the tool's own explanation says it."""
    once = once_reason(metadata)
    if once is not None:
        return once
    return exit_reason(tool) if asks(level, tool) else None


def blocked_message(level: str, tool: str) -> str:
    """What the model reads in place of a refused call's result: the level, and that no
    prompt is coming, so it re-plans rather than retrying."""
    return render_denial(
        f"{tool} was not run and the operator was not asked: "
        + f"this conversation is at the {permission_spec(level).level} permission level",
        hints=[
            "nothing here can change anything until the operator raises the level",
            "say what you would do instead",
        ],
    )
