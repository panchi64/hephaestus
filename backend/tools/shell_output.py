"""A shell result as the model reads it: the command's output fenced as untrusted, with
what the harness and the workspace say about it outside the fence.

The harness writes its status (exit code, timeout, ``[status: …]``, ``[stopped]``) as the
last lines of a result and a truncation marker as the first. Only those exact shapes, at
those ends, are taken out; everything between is what the command printed, which can be
anything, including text shaped like a harness line.
"""

from __future__ import annotations

import re

from core.untrusted import wrap_untrusted

#: The harness's marker for an output it kept only the tail of.
TRUNCATED = re.compile(r"\A\[\.\.\. output truncated, showing last \d+ chars\]\n")
# Exact shapes only: on a clean exit the harness writes no trailer, so the command's own
# last line sits where one would, and anything looser would let it out of the fence. The
# file-size lines are left out because the shell is built without `max_file_bytes`.
_EXIT = r"\[exit code: -?\d+\]"

#: What the harness ends each command tool's result with, per tool.
_TRAILERS: dict[str, re.Pattern[str]] = {
    "run_command": re.compile(
        rf"(?:\A|\n)({_EXIT}|\[Command timed out after \d+(?:\.\d+)?s\])\Z"
    ),
    "check_command": re.compile(rf"(?:\A|\n)(\[status: (?:running|finished)\](?:\n{_EXIT})?)\Z"),
    "stop_command": re.compile(rf"(?:\A|\n)(\[stopped\](?:\n{_EXIT})?)\Z"),
}

#: The harness's words for a command that printed nothing.
_EMPTY = frozenset({"(no output)", "(no output yet)"})

#: How a background command the harness doesn't know is reported.
UNKNOWN_COMMAND = "[Error: unknown command ID "

NOTES_HEADING = "Workspace notes about this call, from the platform, outside the command's output:"


def framed_output(tool: str, text: str) -> str:
    """``text``, a command tool's result, with the command's output fenced and the
    harness's own lines outside the fence. A result that carries no command output
    (``start_command``'s ID line, an egress request) is returned as it is."""
    trailers = _TRAILERS.get(tool)
    if trailers is None:
        return text
    head = TRUNCATED.match(text)
    body = text[head.end() :] if head is not None else text
    status = ""
    found = trailers.search(body)
    if found is not None:
        status = found.group(1)
        body = body[: found.start()]
    elif tool == "run_command":
        # The harness writes an exit code only when it is not zero.
        status = "[exit code: 0]"
    parts: list[str] = []
    if head is not None:
        parts.append(head.group(0).rstrip("\n"))
    if body.strip() and body not in _EMPTY:
        parts.append(wrap_untrusted(body, source="command output"))
    else:
        parts.append(body or "(no output)")
    if status:
        parts.append(status)
    return "\n".join(parts)


def with_notes(result: str, notes: list[str]) -> str:
    """``result`` with what the workspace has to say about the call, under its own heading."""
    if not notes:
        return result
    return "\n\n".join((result, "\n".join((NOTES_HEADING, *notes))))
