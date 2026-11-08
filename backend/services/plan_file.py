"""The plan the agent writes at ``~/session/plan.md``, read into a title, body and steps.

The file is the agent's working copy; ``plan_submit`` reads it into the plan record the
operator approves (``services/plan_mode.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from services.home.paths import SESSION

PLAN_PATH = f"{SESSION.path}/plan.md"

#: The shape ``plan_submit`` reads, for the message that asks for it.
PLAN_SHAPE = (
    "a `# Title` line, then the plan's body, then a `## Steps` section listing the steps "
    + "as a numbered or bulleted list"
)

_TITLE = re.compile(r"^#\s+(.+?)\s*#*\s*$")
_STEPS_HEADING = re.compile(r"^##\s+steps\s*#*\s*$", re.IGNORECASE)
_HEADING = re.compile(r"^#{1,6}\s")
_ITEM = re.compile(r"^\s*(?:\d+[.)]|[-*+])\s+(?:\[[ xX]\]\s+)?(.+?)\s*$")


@dataclass(frozen=True, slots=True)
class PlanText:
    title: str
    body: str
    steps: list[str]


def parse_plan(text: str) -> PlanText | None:
    """The plan in ``text``, or None when it lacks a title or a non-empty steps list."""
    lines = text.splitlines()
    title_at = next((i for i, line in enumerate(lines) if _TITLE.match(line)), None)
    steps_at = next(
        (i for i in range(len(lines) - 1, -1, -1) if _STEPS_HEADING.match(lines[i])), None
    )
    if title_at is None or steps_at is None or steps_at < title_at:
        return None
    title_match = _TITLE.match(lines[title_at])
    if title_match is None:
        return None
    steps: list[str] = []
    rest: list[str] = []
    for at in range(steps_at + 1, len(lines)):
        line = lines[at]
        if _HEADING.match(line):
            rest = lines[at:]
            break
        item = _ITEM.match(line)
        if item is not None:
            steps.append(item.group(1))
        elif line.strip() and steps:
            steps[-1] = f"{steps[-1]} {line.strip()}"
    if not steps:
        return None
    body = "\n".join([*lines[title_at + 1 : steps_at], *rest]).strip()
    return PlanText(title=title_match.group(1), body=body, steps=steps)
