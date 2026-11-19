"""Failed tool calls, worded for the model. Each constructor returns the ``ToolFailed`` for
the tool to raise, so the call reads as failed and spends none of its retry budget."""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import ValidationError
from pydantic_ai import ModelRetry, ToolFailed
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


def invalid_arguments(tool: str, error: Exception) -> ModelRetry:
    """A call whose arguments don't match the tool's schema, one line per problem, in place
    of the bare JSON list the library sends."""
    if isinstance(error, ModelRetry):
        return error
    if not isinstance(error, ValidationError):
        return ModelRetry(render_tool_error(f"the arguments to `{tool}` are invalid: {error}"))
    problems = [
        f"`{'.'.join(str(part) for part in found['loc']) or '(the call)'}`: {found['msg']}"
        for found in error.errors(include_url=False)
    ]
    return ModelRetry(
        render_tool_error(
            f"the arguments to `{tool}` don't match its schema",
            cause="; ".join(problems),
            hints=["call it again with the arguments its description lists"],
        )
    )


def withdrawn(tool: str) -> ToolFailed:
    """A tool offered at the start of the turn whose backing has since gone."""
    return unavailable(
        f"`{tool}` is no longer available",
        hints=[
            "it was switched off, removed or went offline during this turn; carry on without it"
        ],
    )


class WorkspaceFailure(WorkspaceUnavailableError):
    """A workspace that cannot be reached, raised where only a ``WorkspaceUnavailableError``
    may be, carrying the failure the model reads (``tools/recover.py`` raises it)."""

    def __init__(self, failure: ToolFailed) -> None:
        super().__init__(failure.message)
        self.failure: ToolFailed = failure
