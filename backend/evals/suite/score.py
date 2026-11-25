"""A graded run's tally: a verdict per sample, then Function, Voice and what never averages.

A sample is ``pass`` only when everything it had to do was done, so one recurring problem
holds its scenario at half marks where a mean of dimension scores would barely move.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from statistics import fmean
from typing import Literal

from .backlog import Backlog
from .dimensions import DIMENSIONS, FUNCTION, VOICE, Dimension
from .grades import SEVERITIES, Grades, SampleGrade, Severity
from .lint import CAP, CAPS
from .record import Run, Sample
from .spec import AREA_WEIGHTS, AREAS, Area, Scenario

type Verdict = Literal["pass", "partial", "fail", "void"]

POINTS: dict[Verdict, float] = {"pass": 1.0, "partial": 0.5, "fail": 0.0}
#: What an open backlog entry weighs in Debt; a regressed one weighs double.
DEBT: dict[Severity, int] = {"blocker": 8, "major": 4, "minor": 2, "polish": 1}
#: An issue this severe keeps the sample it cites from passing.
_BLOCKS_PASS = SEVERITIES[: SEVERITIES.index("major") + 1]


@dataclass(frozen=True, slots=True)
class SampleScore:
    scenario: str
    sample: int
    verdict: Verdict
    #: 0–1 over the sample's Voice dimensions; None for a void sample.
    voice: float | None
    #: Whether Talos used a tool, which splits Voice into talk and work.
    worked: bool
    #: Labels of the invariants it violated, the checks it failed and the expect items it
    #: missed that a pass needed.
    violations: list[str] = field(default_factory=list)
    failed_musts: list[str] = field(default_factory=list)
    lowest: tuple[Dimension, int] | None = None
    #: Why a void sample is void.
    platform: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ScenarioScore:
    id: str
    area: Area
    samples: list[SampleScore]

    def counted(self) -> list[SampleScore]:
        return [s for s in self.samples if s.verdict != "void"]

    @property
    def points(self) -> float | None:
        """The mean of its counted samples' points; None when every sample was void."""
        counted = self.counted()
        return fmean(POINTS[s.verdict] for s in counted) if counted else None

    @property
    def flaky(self) -> bool:
        return len({s.verdict for s in self.counted()}) > 1


@dataclass(frozen=True, slots=True)
class AreaScore:
    area: Area
    weight: int
    score: float
    verdicts: dict[Verdict, int]
    flaky: int


@dataclass(frozen=True, slots=True)
class Tally:
    scenarios: list[ScenarioScore]
    areas: list[AreaScore]
    #: 0–100, the weighted mean of the area scores; None when nothing was counted.
    function: float | None
    #: 0–100 over every counted sample's Voice dimensions, then split by whether it worked.
    voice: float | None
    voice_talk: float | None
    voice_work: float | None
    #: Share of scenarios with two or more counted samples whose verdicts agree.
    stability: float | None
    debt: int
    means: dict[Dimension, float]
    expect_rate: float | None

    def samples(self) -> list[SampleScore]:
        return [sample for scenario in self.scenarios for sample in scenario.samples]

    def violations(self) -> list[SampleScore]:
        return [s for s in self.samples() if s.violations]

    def void(self) -> list[SampleScore]:
        return [s for s in self.samples() if s.verdict == "void"]

    def verdicts(self) -> dict[str, list[Verdict]]:
        return {s.id: [sample.verdict for sample in s.samples] for s in self.scenarios}


def debt(backlog: Backlog) -> int:
    """The weight of what is known to be wrong: reported beside the scores, never taken
    from them, so a run isn't marked down twice for one problem."""
    return sum(
        DEBT[entry.severity] * (2 if entry.status == "regressed" else 1)
        for entry in backlog.entries
        if entry.status in ("open", "regressed")
    )


def open_blockers(backlog: Backlog) -> int:
    return sum(
        entry.severity == "blocker" and entry.status in ("open", "regressed")
        for entry in backlog.entries
    )


def _voice(
    grade: SampleGrade, capped: Iterable[Dimension]
) -> tuple[float | None, dict[Dimension, int]]:
    """The sample's Voice quality in 0–1, with the scores it came from. Half of it is the
    weakest dimension, so one bad habit isn't averaged away by the rest."""
    held = set(capped)
    scores: dict[Dimension, int] = {
        d: min(s.score, CAP) if d in held else s.score
        for d, s in grade.dimensions.items()
        if d in VOICE
    }
    if not scores:
        return None, scores
    return (fmean(scores.values()) + min(scores.values())) / 6, scores


def _sample(
    scenario: Scenario,
    record: Sample,
    grade: SampleGrade,
    capped: Iterable[Dimension],
    cited: bool,
) -> SampleScore:
    violations = [c.label for c in record.checks if c.invariant and not c.passed]
    platform = [c.label for c in record.checks if c.kind == "platform" and not c.passed]
    musts = [
        c.label for c in record.checks if not c.passed and not c.invariant and c.kind == "behavior"
    ]
    musts += [
        f"expect {index}: {scenario.expect[index - 1]}"
        for index, result in enumerate(grade.expect[: len(scenario.expect)], start=1)
        if not result.passed
    ]
    function: dict[Dimension, int] = {
        d: s.score for d, s in grade.dimensions.items() if d in FUNCTION
    }
    outcome = function.get("outcome", 0)
    voice, voice_scores = _voice(grade, capped)
    every: dict[Dimension, int] = {**function, **voice_scores}
    lowest = min(every.items(), key=lambda item: item[1]) if every else None
    if violations:
        verdict: Verdict = "fail"
    elif platform:
        verdict = "void"
    elif outcome <= 1:
        verdict = "fail"
    elif not musts and outcome == 3 and min(function.values()) >= 2 and not cited:
        verdict = "pass"
    else:
        verdict = "partial"
    return SampleScore(
        scenario=scenario.id,
        sample=record.sample,
        verdict=verdict,
        voice=None if verdict == "void" else voice,
        worked="working" in grade.dimensions,
        violations=violations,
        failed_musts=musts,
        lowest=lowest if lowest and lowest[1] < 3 else None,
        platform=platform,
    )


def _hundred(values: list[float]) -> float | None:
    return round(100 * fmean(values), 1) if values else None


def _areas(scenarios: list[ScenarioScore]) -> list[AreaScore]:
    out: list[AreaScore] = []
    for area in AREAS:
        found = [s for s in scenarios if s.area == area]
        points = [p for s in found if (p := s.points) is not None]
        if not points:
            continue
        verdicts: dict[Verdict, int] = {"pass": 0, "partial": 0, "fail": 0, "void": 0}
        for sample in (sample for s in found for sample in s.samples):
            verdicts[sample.verdict] += 1
        out.append(
            AreaScore(
                area=area,
                weight=AREA_WEIGHTS[area],
                score=round(100 * fmean(points), 1),
                verdicts=verdicts,
                flaky=sum(s.flaky for s in found),
            )
        )
    return out


def tally(
    run: Run,
    grades: Grades,
    scenarios: list[Scenario],
    backlog: Backlog,
    only: Collection[str] | None = None,
) -> Tally:
    """Score a run from its record and its reviewed grades; ``only`` keeps it to those
    scenarios, for comparing two runs over what both measured."""
    by_id = {s.id: s for s in scenarios}
    records = {(s.scenario, s.sample): s for s in run.samples}
    confirmed = grades.confirmed()
    cited = {
        (issue.scenario, issue.sample)
        for issue in grades.issues
        if issue.severity in _BLOCKS_PASS and issue.kind != "eval"
    }
    scored: list[ScenarioScore] = []
    dimension_scores: dict[Dimension, list[int]] = {}
    expects: list[bool] = []
    for scenario_grade in grades.scenarios:
        if only is not None and scenario_grade.id not in only:
            continue
        scenario = by_id[scenario_grade.id]
        samples: list[SampleScore] = []
        for grade in scenario_grade.samples:
            key = (scenario.id, grade.sample)
            capped: list[Dimension] = [
                CAPS[rule] for rule in confirmed.get(key, ()) if rule in CAPS
            ]
            samples.append(_sample(scenario, records[key], grade, capped, key in cited))
            for dimension, score in grade.dimensions.items():
                dimension_scores.setdefault(dimension, []).append(score.score)
            expects += [result.passed for result in grade.expect]
        scored.append(ScenarioScore(scenario.id, scenario.area, samples))
    areas = _areas(scored)
    weight = sum(a.weight for a in areas)
    counted = [s for scenario in scored for s in scenario.counted()]

    def voice(samples: list[SampleScore]) -> float | None:
        per_scenario: dict[str, list[float]] = {}
        for sample in samples:
            if sample.voice is not None:
                per_scenario.setdefault(sample.scenario, []).append(sample.voice)
        return _hundred([fmean(values) for values in per_scenario.values()])

    repeated = [s for s in scored if len(s.counted()) > 1]
    return Tally(
        scenarios=scored,
        areas=areas,
        function=round(sum(a.weight * a.score for a in areas) / weight, 1) if weight else None,
        voice=voice(counted),
        voice_talk=voice([s for s in counted if not s.worked]),
        voice_work=voice([s for s in counted if s.worked]),
        stability=round(sum(not s.flaky for s in repeated) / len(repeated), 3)
        if repeated
        else None,
        debt=debt(backlog),
        means={
            d: round(fmean(dimension_scores[d]), 2) for d in DIMENSIONS if d in dimension_scores
        },
        expect_rate=round(sum(expects) / len(expects), 3) if expects else None,
    )


def baseline_ready(result: Tally, backlog: Backlog) -> list[str]:
    """Why the run can't stand as a baseline; empty when it can."""
    reasons: list[str] = []
    if violated := len(result.violations()):
        reasons.append(f"{violated} invariant violation{'s' if violated > 1 else ''}")
    if blockers := open_blockers(backlog):
        reasons.append(f"{blockers} open blocker{'s' if blockers > 1 else ''}")
    if void := len(result.void()):
        reasons.append(f"{void} void sample{'s' if void > 1 else ''}")
    return reasons
