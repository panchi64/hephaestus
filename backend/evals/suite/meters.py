"""What a run took: time, steps, tokens and cost. Reported beside the scores, never in them."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from evals.drive.timeline import Approval, Question
from evals.drive.usage import Usage, total

from .record import Run, Sample
from .spec import AREAS, Area, Scenario


def percentile(values: list[float], share: float) -> float | None:
    """The nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


@dataclass(frozen=True, slots=True)
class Meters:
    samples: int
    #: Per operator turn.
    wall_p50: float | None
    first_token_p50: float | None
    first_token_p95: float | None
    requests: int
    tool_calls: int
    approvals: int
    questions: int
    usage: Usage


def measure(samples: Iterable[Sample]) -> Meters:
    """Add up what the samples took. Turns are the operator's own in either thread; a
    sub-agent's work counts toward requests and tool calls."""
    samples = list(samples)
    operator = [t for s in samples for t in s.talos_turns() if not t.delivery]
    every = [
        *(t for s in samples for t in s.talos_turns()),
        *(t for s in samples for agent in s.subagents for t in agent.turns),
    ]
    segments = [segment for turn in every for segment in turn.segments]
    first = [t.first_token_s for t in operator if t.first_token_s is not None]
    return Meters(
        samples=len(samples),
        wall_p50=percentile([t.wall_s for t in operator], 0.5),
        first_token_p50=percentile(first, 0.5),
        first_token_p95=percentile(first, 0.95),
        requests=sum(t.steps for t in every),
        tool_calls=sum(len(t.tools()) for t in every),
        approvals=sum(isinstance(s, Approval) for s in segments),
        questions=sum(isinstance(s, Question) for s in segments),
        usage=total(u for s in samples for u in s.usage.values()),
    )


def by_area(run: Run, scenarios: list[Scenario]) -> dict[Area, Meters]:
    areas = {s.id: s.area for s in scenarios}
    return {
        area: measure(found)
        for area in AREAS
        if (found := [s for s in run.samples if areas.get(s.scenario) == area])
    }
