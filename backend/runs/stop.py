"""Who or what stopped a run, for the run itself and for the inbox's next-turn notice."""

from __future__ import annotations

from enum import StrEnum


class StopCause(StrEnum):
    operator = "operator"
    parent = "parent"
    time_limit = "time_limit"
    turn_limit = "turn_limit"
    loop = "loop"
    context_full = "context_full"
    refusal = "refusal"
    shutdown = "shutdown"
    deleted = "deleted"
    restart = "restart"
    error = "error"


_STOPPED_BY: dict[StopCause, str] = {
    StopCause.operator: "the operator",
    StopCause.parent: "the agent that launched you",
    StopCause.time_limit: "the platform's time limit",
    StopCause.turn_limit: "the platform's request limit for one turn",
    StopCause.loop: "the platform, after the same action repeated without progress",
    StopCause.context_full: "the platform, when the conversation outgrew the context window",
    StopCause.refusal: "a refusal",
    StopCause.shutdown: "the platform shutting down",
    StopCause.deleted: "the conversation being deleted",
    StopCause.restart: "a restart of the platform",
    StopCause.error: "an error",
}


def describe_stop(cause: StopCause | None) -> str:
    """Who or what stopped a turn, worded for the agent whose turn it was."""
    return _STOPPED_BY[cause] if cause is not None else "the platform"


_STOPPED: dict[StopCause, str] = {
    StopCause.operator: "stopped by the operator",
    StopCause.parent: "stopped by its parent",
    StopCause.time_limit: "stopped at its time limit",
    StopCause.turn_limit: "stopped at its turn limit",
    StopCause.loop: "stopped for repeating an action without progress",
    StopCause.context_full: "stopped when its context filled",
    StopCause.refusal: "stopped by a refusal",
    StopCause.shutdown: "stopped when the platform shut down",
    StopCause.deleted: "stopped when its conversation was deleted",
    StopCause.restart: "stopped by a restart",
    StopCause.error: "stopped by an error",
}


def stopped_phrase(cause: StopCause | None) -> str:
    """How a stopped run is described to the operator or to a parent agent."""
    return _STOPPED[cause] if cause is not None else "stopped"


def cancelled_phrase(cause: StopCause | None) -> str:
    """A cancelled turn's stored reason, which the transcript shows after "Stopped:"."""
    return "cancelled" + stopped_phrase(cause).removeprefix("stopped")
