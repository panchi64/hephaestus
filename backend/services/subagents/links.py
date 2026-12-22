"""Which sub-agent a delegation call was about, for the operator's work log."""

from __future__ import annotations

from services.shapes import as_dict, as_list
from services.subagents.launcher import ROOT_HANDLE

#: The result key naming the agent, by tool. ``agents_list`` is not here: it is about the
#: whole tree.
_NAMED_BY = {
    "agents_spawn": "name",
    "agents_message": "to",
    "agents_merge": "name",
    "agents_discard": "name",
}

_STOP_TOOL = "agents_stop"


def agent_of(tool_name: str, result: object) -> str | None:
    """The handle of the agent a returned delegation call was about, or None for any other
    call and for a message to the thread at the top of the tree. Read off the result, which
    names the agent the call reached rather than the callsign or address the model wrote."""
    recorded = as_dict(result)
    if recorded is None:
        return None
    if tool_name == _STOP_TOOL:
        stopped = as_list(recorded.get("stopped"))
        named = stopped[0] if stopped else None
    else:
        named = recorded.get(_NAMED_BY.get(tool_name, ""))
    return named if isinstance(named, str) and named != ROOT_HANDLE else None
