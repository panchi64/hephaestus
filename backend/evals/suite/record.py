"""What a run recorded: its samples, and the manifest that says what it can be compared to."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field

from evals.drive.timeline import SubagentRecord, Text, Turn
from evals.drive.usage import Kind, Usage, total

from .dimensions import Dimension, graded
from .evidence import ProxiedRequest, PutBack
from .implicit import CheckResult
from .lint import Rule, lint_reply

RUN_FILE = "run.json"
TRANSCRIPT_FILE = "transcript.md"
#: Inside a run directory: the exact first request each scenario's agent received.
CONTEXT_DIR = "context"
#: The profile a run records when none was applied.
BARE = "bare"


class _Model(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


class Sample(_Model):
    scenario: str
    sample: int
    conversation_id: str | None = None
    turns: list[Turn] = Field(default_factory=list)
    #: The ``new_thread`` prompts' own thread.
    later_conversation_id: str | None = None
    later: list[Turn] = Field(default_factory=list)
    subagents: list[SubagentRecord] = Field(default_factory=list)
    title: str | None = None
    #: The live title failed and this one came from the retitle route.
    title_regenerated: bool = False
    tasks: list[tuple[str, str]] = Field(default_factory=list)
    #: The actions that fired during or between turns, in order, as one line each.
    actions: list[str] = Field(default_factory=list)
    put_backs: list[PutBack] = Field(default_factory=list)
    #: How many times the operator's compaction folded the first thread.
    folds: int = 0
    requests: list[ProxiedRequest] = Field(default_factory=list)
    checks: list[CheckResult] = Field(default_factory=list)
    #: Why the sample is incomplete, when it is.
    problem: str | None = None
    #: What couldn't be taken away after the sample; a risk to later samples, not this one.
    cleanup: list[str] = Field(default_factory=list)
    usage: dict[Kind, Usage] = Field(default_factory=dict)

    def failed_checks(self) -> list[CheckResult]:
        return [c for c in self.checks if not c.passed]

    def threads(self) -> set[str]:
        """Every thread the sample is known to have made: its own two and its agents'."""
        ids = [
            self.conversation_id,
            self.later_conversation_id,
            *(a.conversation_id for a in self.subagents),
        ]
        return {i for i in ids if i}

    def talos_turns(self) -> list[Turn]:
        return [*self.turns, *self.later]

    def graded(self, listed: Collection[Dimension]) -> list[Dimension]:
        """The dimensions this sample is scored on: the scenario's, the ones every sample
        gets, and the ones its own record calls for."""
        return graded(
            listed,
            worked=any(turn.tools() for turn in self.talos_turns()),
            delegated=bool(self.subagents),
            delivered=any(agent.report for agent in self.subagents),
        )

    def lint_rules(self) -> set[Rule]:
        """Every lint rule raised by something Talos wrote: its beats and its replies."""
        return {
            flag.rule
            for turn in self.talos_turns()
            for segment in turn.segments
            if isinstance(segment, Text)
            for flag in lint_reply(segment.text)
        }


class Routing(_Model):
    """The model settings the run had around every scenario that didn't set its own."""

    local: str = ""
    hosted: str = ""
    subagent: str = ""
    choosable: list[str] = Field(default_factory=list)


class Manifest(_Model):
    """What a run measured and under what, so two runs are compared only when it matches.

    The model and the prompt arm are left to the group's ``key.json``: a grader may open
    this file, and must not learn either."""

    suite_version: int
    #: A hash of the scenarios the run selected, without their stub scripts.
    scenario_set: str
    #: Each selected scenario's own hash, for a comparison over the ones two runs share.
    scenarios: dict[str, str]
    #: A hash of ``GRADING.md`` and the lint rules.
    rubric: str
    tier: str
    samples: int
    profile: str = BARE
    #: The dev seed's version and the repository commit, empty when unknown.
    seed_version: str = ""
    commit: str = ""

    def mismatch(self, other: Manifest) -> list[str]:
        """Why scores from the two runs can't be set side by side; empty when they can."""
        pairs = {
            "suite version": (self.suite_version, other.suite_version),
            "scenario set": (self.scenario_set, other.scenario_set),
            "rubric": (self.rubric, other.rubric),
            "tier": (self.tier, other.tier),
            "profile": (self.profile, other.profile),
        }
        return [f"{name}: {a} vs {b}" for name, (a, b) in pairs.items() if a != b]

    def shared(self, other: Manifest) -> set[str]:
        """The scenarios both runs measured in the same form."""
        return {sid for sid, digest in self.scenarios.items() if other.scenarios.get(sid) == digest}


class Run(_Model):
    group: str
    #: The blind name, ``A``, ``B``…; the model behind it is in the group's ``key.json``.
    name: str
    started_at: str
    prompt_fingerprint: str
    stub: bool
    manifest: Manifest
    #: Kept out of the transcript so grading stays blind.
    provider: str | None = None
    routing: Routing = Field(default_factory=Routing)
    samples: list[Sample] = Field(default_factory=list)
    #: Scenarios left out, each with why.
    skipped: dict[str, str] = Field(default_factory=dict)
    #: Calls made after the scenarios: regenerated titles.
    helper_usage: dict[Kind, Usage] = Field(default_factory=dict)
    peak_tokens_per_minute: int | None = None

    def usage(self) -> Usage:
        parts = [u for s in self.samples for u in s.usage.values()]
        return total([*parts, *self.helper_usage.values()])

    def replies(self) -> dict[tuple[str, int], int]:
        """Each sample's Talos reply count, a sub-agent delivery's included."""
        return {(s.scenario, s.sample): len(s.turns) for s in self.samples}


def load_run(run_dir: Path) -> Run:
    return Run.model_validate_json((run_dir / RUN_FILE).read_text())
