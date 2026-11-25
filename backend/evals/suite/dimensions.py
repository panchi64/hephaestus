"""The rubric's dimensions: which family each belongs to and when a sample is scored on it."""

from __future__ import annotations

from collections.abc import Collection
from typing import Literal

type Dimension = Literal[
    "outcome",
    "flow",
    "tool_use",
    "solving",
    "delegation",
    "subagent",
    "character",
    "directness",
    "shape",
    "boilerplate",
    "register",
    "humor",
    "working",
    "title",
    "report",
]
type Family = Literal["function", "voice"]

#: In rubric order. ``GRADING.md`` defines each one; a test keeps the two in step.
FUNCTION: tuple[Dimension, ...] = (
    "outcome",
    "flow",
    "tool_use",
    "solving",
    "delegation",
    "subagent",
)
VOICE: tuple[Dimension, ...] = (
    "character",
    "directness",
    "shape",
    "boilerplate",
    "register",
    "humor",
    "working",
    "title",
    "report",
)
DIMENSIONS: tuple[Dimension, ...] = (*FUNCTION, *VOICE)

#: Scored on every sample.
ALWAYS: frozenset[Dimension] = frozenset({"outcome", "flow", "character", "humor", "title"})
#: Scored when the record shows their subject: Talos called a tool, a sub-agent ran, a
#: sub-agent's report reached Talos. A scenario never lists these or the ALWAYS ones.
AUTO: frozenset[Dimension] = frozenset({"working", "subagent", "report"})


def family(dimension: Dimension) -> Family:
    return "function" if dimension in FUNCTION else "voice"


def graded(
    listed: Collection[Dimension], *, worked: bool, delegated: bool, delivered: bool
) -> list[Dimension]:
    """The dimensions one sample is scored on, in rubric order."""
    auto = {"working": worked, "subagent": delegated, "report": delivered}
    return [d for d in DIMENSIONS if d in ALWAYS or d in listed or auto.get(d, False)]
