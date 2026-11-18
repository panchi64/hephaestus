"""Failed tool calls, worded for the model. Each constructor returns the ``ToolFailed`` for
the tool to raise, so the call reads as failed and spends none of its retry budget."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai import ToolFailed
from pydantic_ai.workspaces import WorkspaceUnavailableError

from core.diagnostics import REFUSED_CODE, UNAVAILABLE_CODE, render_tool_error


def unavailable(what: str, *, cause: str | None = None, hints: Sequence[str] = ()) -> ToolFailed:
    """Something the call needs is not there: no VM, no workspace, a service not set up."""
    return ToolFailed(render_tool_error(what, cause=cause, hints=hints, code=UNAVAILABLE_CODE))


def refused(what: str, *, cause: str | None = None, hints: Sequence[str] = ()) -> ToolFailed:
    """A policy turned the call down without asking the operator."""
    return ToolFailed(render_tool_error(what, cause=cause, hints=hints, code=REFUSED_CODE))


def failed(what: str, *, cause: str | None = None, hints: Sequence[str] = ()) -> ToolFailed:
    """The call ran and its domain said no: a merge conflict, a send the server rejected."""
    return ToolFailed(render_tool_error(what, cause=cause, hints=hints))


def withdrawn(tool: str) -> ToolFailed:
    """A tool offered at the start of the turn whose backing has since gone."""
    return unavailable(
        f"`{tool}` is no longer available",
        hints=["it was switched off or removed during this turn; carry on without it"],
    )


class WorkspaceFailure(WorkspaceUnavailableError):
    """A workspace that cannot be reached, raised where only a ``WorkspaceUnavailableError``
    may be, carrying the failure the model reads (``tools/recover.py`` raises it)."""

    def __init__(self, failure: ToolFailed) -> None:
        super().__init__(failure.message)
        self.failure: ToolFailed = failure
