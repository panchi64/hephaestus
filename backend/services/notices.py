"""Notices stored before they were typed parts (``core.parts.Notice``): the open-tasks
reminder, a verification nudge, as a ``kind``-ed envelope (``core/workspace_envelope.py``)."""

from __future__ import annotations

from core.workspace_envelope import NOTICE_TAG, read_envelope


def notice_body(text: str) -> tuple[str, str] | None:
    """``(kind, body)`` of a notice envelope, or None for anything else."""
    found = read_envelope(text)
    if found is None or found.tag != NOTICE_TAG or found.kind is None:
        return None
    return found.kind, found.body
