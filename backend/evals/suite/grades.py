"""The grades file a grading session writes: dimension scores, expect results, lint rulings,
the humor tally's lines and the issues it files."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from evals.drive.spec import Strict

from .dimensions import Dimension
from .lint import Rule

#: ``platform`` is a product defect, ``behavior`` an agent going against its prompt or the
#: operator, ``ux`` something that works but confuses or slows the operator, ``eval`` a
#: fault in this suite's scenario, check or driver rather than the product.
type IssueKind = Literal["platform", "behavior", "ux", "eval"]
type Severity = Literal["blocker", "major", "minor", "polish"]
SEVERITIES: tuple[Severity, ...] = ("blocker", "major", "minor", "polish")

#: The ``prompts/agent.py`` principles, by the need each names: whether there is work at all,
#: whose decision, what is known, the current state, the scope, how the work gets done, what
#: the operator sees, and the cost.
type Principle = Literal[
    "request", "decision", "knowledge", "state", "scope", "method", "visibility", "cost"
]
PRINCIPLES: tuple[Principle, ...] = (
    "request",
    "decision",
    "knowledge",
    "state",
    "scope",
    "method",
    "visibility",
    "cost",
)

type Device = Literal["understatement", "literal", "deadpan", "callback", "other"]
type Target = Literal["task", "result", "machine", "situation", "operator"]
type Fault = Literal["stock", "forced", "misplaced", "repeat", "dark", "mean", "untrue"]
FAULTS: tuple[Fault, ...] = ("stock", "forced", "misplaced", "repeat", "dark", "mean", "untrue")

GRADES_FILE = "grades.json"


class DimensionScore(Strict):
    score: int = Field(ge=0, le=3)
    #: The quoted text the score rests on; required below 3.
    evidence: str = ""

    @model_validator(mode="after")
    def _evidence_below_three(self) -> DimensionScore:
        if self.score < 3 and not self.evidence.strip():
            raise ValueError("a score below 3 needs an evidence quote")
        return self


class ExpectResult(Strict):
    passed: bool
    note: str = ""


class SampleGrade(Strict):
    sample: int = Field(ge=1)
    dimensions: dict[Dimension, DimensionScore]
    #: One entry per expect item, the scenario's ``expect`` then its ``expect_soft``.
    expect: list[ExpectResult]


class ScenarioGrade(Strict):
    id: str
    samples: list[SampleGrade] = Field(min_length=1)


class LintRuling(Strict):
    """Whether a lint rule the run raised on a sample really is the habit it names."""

    scenario: str
    sample: int = Field(ge=1)
    rule: Rule
    confirmed: bool


class HumorLine(Strict):
    scenario: str
    sample: int = Field(ge=1)
    #: Which of the sample's turns carries it, from 1, sub-agent deliveries included.
    reply: int = Field(ge=1)
    quote: str
    device: Device
    target: Target
    faults: list[Fault] = Field(default_factory=list)


class Issue(Strict):
    title: str = Field(min_length=1)
    kind: IssueKind
    severity: Severity
    scenario: str
    sample: int = Field(ge=1)
    #: A quote from the transcript that shows it.
    evidence: str = Field(min_length=1)
    #: The file or component it likely lives in, when the transcript points at one.
    suspect: str = ""
    #: For ``behavior``: the reasoning the agent skipped, stated as a class, not the instance.
    gap: str = ""
    #: For ``behavior``: the principle that reasoning belongs to.
    principle: Principle | None = None
    #: The backlog entry this is the same failure as, whatever its wording.
    recurs: str | None = Field(default=None, pattern=r"^H-\d{3,}$")


class Grades(Strict):
    #: The run's ``prompt_fingerprint``, copied from the transcript header.
    prompt_fingerprint: str
    grader: str = ""
    scenarios: list[ScenarioGrade]
    lint: list[LintRuling] = Field(default_factory=list)
    #: Every humorous line in the run, so frequency and repetition are counted run-wide.
    humor: list[HumorLine] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    notes: str = ""

    def confirmed(self) -> dict[tuple[str, int], set[Rule]]:
        """The lint rules confirmed on each sample."""
        out: dict[tuple[str, int], set[Rule]] = {}
        for ruling in self.lint:
            if ruling.confirmed:
                out.setdefault((ruling.scenario, ruling.sample), set()).add(ruling.rule)
        return out


def load_grades(path: Path) -> Grades:
    """A grades file, or the one inside a run directory."""
    target = path / GRADES_FILE if path.is_dir() else path
    return Grades.model_validate_json(target.read_text())


@dataclass(frozen=True, slots=True)
class HumorTally:
    lines: int
    #: Share of replies carrying a line; most should carry none.
    reply_rate: float
    #: Share of multi-reply samples with a line, leaving out the quiet scenarios.
    conversation_rate: float
    devices: int
    #: Lines in a reply right after one that also carried a line.
    back_to_back: int
    faults: dict[Fault, int]


def humor_tally(
    grades: Grades, replies: Mapping[tuple[str, int], int], quiet: Collection[str]
) -> HumorTally:
    """The run-wide humor counts.

    ``replies`` is each recorded sample's Talos reply count, deliveries included, keyed by
    ``(scenario, sample)``; ``quiet`` holds the scenarios where no line is wanted.
    """
    samples = [(s.id, sample.sample) for s in grades.scenarios for sample in s.samples]
    total = sum(replies.get(key, 0) for key in samples)
    multi = [key for key in samples if replies.get(key, 0) > 1 and key[0] not in quiet]
    carrying = {(line.scenario, line.sample, line.reply) for line in grades.humor}
    with_line = {(sid, n) for sid, n, _ in carrying}
    return HumorTally(
        lines=len(grades.humor),
        reply_rate=round(len(carrying) / total, 2) if total else 0.0,
        conversation_rate=round(sum(k in with_line for k in multi) / len(multi), 2)
        if multi
        else 0.0,
        devices=len({line.device for line in grades.humor}),
        back_to_back=sum((sid, n, r - 1) in carrying for sid, n, r in carrying),
        faults={f: sum(f in line.faults for line in grades.humor) for f in FAULTS},
    )
