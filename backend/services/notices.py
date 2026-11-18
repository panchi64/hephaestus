"""The two workspace envelopes that carry a ``kind``: notices and per-turn context.

A notice (the open-tasks reminder, a verification nudge) is a message of its own; context
(the task list, session files, memory recall) rides the operator's message. Both are built
and recognised through ``core/workspace_envelope.py``, so a new kind needs no change here.
"""

from __future__ import annotations

from core.workspace_envelope import CONTEXT_TAG, NOTICE_TAG, envelope, read_envelope

_NOTICE_ABOUT = "they have not seen this and are not waiting on a reply to it."
_CONTEXT_ABOUT = "state attached to the operator's message; they did not write it."


def notice_envelope(kind: str, text: str, *, about: str | None = None) -> str:
    """A ``kind`` notice, framed as one.

    ``about`` replaces the default description for a notice the operator is waiting on."""
    return envelope(NOTICE_TAG, about or _NOTICE_ABOUT, text, kind=kind)


def notice_body(text: str) -> tuple[str, str] | None:
    """``(kind, body)`` of a notice envelope, or None for anything else."""
    return _kinded(text, NOTICE_TAG)


def context_envelope(kind: str, text: str, *, about: str | None = None) -> str:
    """``text`` as ``kind`` context riding the operator's message, framed as the workspace's.

    ``about`` replaces the default description for context the operator did ask for."""
    return envelope(CONTEXT_TAG, about or _CONTEXT_ABOUT, text, kind=kind)


def context_open(kind: str) -> str:
    """The opening tag of a ``kind`` context envelope, for readers that cut at it."""
    return f'<{CONTEXT_TAG} kind="{kind}">'


def _kinded(text: str, tag: str) -> tuple[str, str] | None:
    found = read_envelope(text)
    if found is None or found.tag != tag or found.kind is None:
        return None
    return found.kind, found.body
