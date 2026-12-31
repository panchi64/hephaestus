"""A unified diff of two texts, as git writes one."""

from __future__ import annotations

import difflib

_NO_NEWLINE = "\n\\ No newline at end of file\n"


def _lines(text: str) -> list[str]:
    """``text`` split after each ``\\n`` alone. ``splitlines`` also splits at form feeds and
    Unicode separators, and a reader splitting at ``\\n`` then finds the hunk counts wrong."""
    *whole, last = text.split("\n")
    lines = [f"{line}\n" for line in whole]
    return [*lines, last] if last else lines


def unified_diff(before: str, after: str, *, fromfile: str, tofile: str) -> str:
    """The change from ``before`` to ``after``, or "" for none. A last line without a newline
    is followed by git's note saying so, which keeps the next line off the end of it.

    Args:
        before: The old text.
        after: The new text.
        fromfile: The path on the ``---`` line.
        tofile: The path on the ``+++`` line.

    Returns:
        The diff, ending in a newline.
    """
    return "".join(
        line if line.endswith("\n") else line + _NO_NEWLINE
        for line in difflib.unified_diff(
            _lines(before), _lines(after), fromfile=fromfile, tofile=tofile
        )
    )
