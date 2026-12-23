"""What a parent agent reads when an agent it spawned ends: how it ended, its report, and what
to do next.

Private (the underscore keeps manifest discovery from taking it for a feature).
"""

from __future__ import annotations

from collections.abc import Sequence

from core.untrusted import elide_middle_fenced
from runs.stop import StopCause, stopped_phrase
from services.subagents.callsigns import designation
from services.subagents.report import report_heading

#: What a parent is told about an agent the operator stopped.
OPERATOR_STOPPED = (
    "The operator stopped this agent. Don't relaunch it or redo its task unless the operator asks."
)

#: What a parent is told about an agent it stopped itself.
RESPAWN_HINT = "Spawn a new agent if the work still needs doing."

#: What introduces a stopped agent's last reply, which it never filed as a report.
STOPPED_LAST_REPLY = "Its last reply in its own thread, which is not a report:"

#: How each ending that leaves partial work reads, which its parent can continue.
CUT_OFF = {
    StopCause.time_limit: "stopped after going quiet too long",
    StopCause.turn_limit: "stopped at its turn limit",
    StopCause.restart: "stopped by a restart",
}


def _status_label(status: str, cause: StopCause | None, *, filed: str | None) -> str:
    if status not in {"cancelled", "stopped"}:
        return status
    after = f"after filing a {filed} report" if filed else "before filing a report"
    phrase = CUT_OFF.get(cause) if status == "stopped" and cause is not None else None
    return f"{phrase or stopped_phrase(cause)}, {after}"


def _preview(summary: str, handle: str, limit: int) -> str:
    """A report over ``limit`` characters as its head and tail, with where to read it all."""
    shown = elide_middle_fenced(summary, limit)
    if shown == summary:
        return summary
    return (
        f"{shown}\n\n"
        + f"This report is long: read the full report with `agents_list` (name `{handle}`), "
        + "passing each page's `next_start` as `start` for the next."
    )


def _recovery(status: str, handle: str, cause: StopCause | None = None) -> list[str]:
    """What the parent can do next, for a report that did not end in finished work."""
    if status == "cancelled" and cause is StopCause.operator:
        return [OPERATOR_STOPPED]
    if status == "stopped":
        return [
            "its work is partial",
            f"continue it with `agents_message` to `{handle}`; it picks up where it stopped",
            "or take the work back and do it yourself",
        ]
    if status == "blocked":
        return [
            f"answer it with `agents_message` to `{handle}`; it picks up where it stopped",
            f"or `agents_stop` `{handle}` and take the work back",
        ]
    if status == "failed":
        return [
            "spawn a fresh agent with a narrower brief that avoids what broke",
            "or take the work back and do it yourself",
        ]
    return []


def report_text(
    status: str,
    handle: str,
    spec_name: str,
    summary: str | None,
    error: str | None,
    parked: str | None,
    *,
    callsign: str = "",
    agent_class: str = "",
    cause: StopCause | None = None,
    filed: str | None = None,
    preview_chars: int | None = None,
    working: Sequence[str] | None = None,
) -> str:
    """A sub-agent's hand-back as the launching model reads it."""
    # Named by handle, since several sub-agents may share a spec; the operator may use the
    # callsign or class instead.
    extras = [name for name in (designation(callsign, agent_class),) if name]
    if spec_name != handle:
        extras.append(spec_name)
    stopped = status in {"cancelled", "stopped"}
    parts = [report_heading(handle, extras, _status_label(status, cause, filed=filed))]
    if error and not stopped:
        parts.append(f"error: {error}")
    if summary:
        shown = summary if preview_chars is None else _preview(summary, handle, preview_chars)
        # A stopped agent's summary is a report only if it filed one.
        parts.append(shown if filed or not stopped else f"{STOPPED_LAST_REPLY}\n\n{shown}")
    if parked:
        parts.append(parked)
    hints = _recovery(status, handle, cause)
    if hints:
        parts.append("\n".join(f"  help: {hint}" for hint in hints))
    if working:
        listed = ", ".join(f"`{name}`" for name in working)
        parts.append(f"Still working when this was filed: {listed}.")
    elif working is not None:
        parts.append("None of your other agents is working.")
    return "\n\n".join(parts)
