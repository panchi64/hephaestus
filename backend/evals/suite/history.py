"""Every graded run, oldest first, one table per thing measured: runs share a table only
when their scores can be read down it. Printed and written to ``runs/HISTORY.md``.

    uv run python -m evals.suite.history
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from .backlog import Backlog, read_backlog
from .grades import GRADES_FILE, load_grades
from .record import RUN_FILE, load_run
from .review import FIRST_FILE, REVIEW_FILE, Review, agreement
from .score import tally
from .spec import RUNS_DIR, Scenario, load_scenarios
from .variants import ArmKey, load_key

HISTORY_FILE = "HISTORY.md"


@dataclass(frozen=True, slots=True)
class Row:
    started: str
    run: str
    model: str
    arm: str
    fingerprint: str
    #: What the run measured: tier, profile, scenario set, rubric, suite version.
    measured: tuple[str, str, str, str, int]
    function: float | None
    voice: float | None
    stability: float | None
    violations: int
    void: int
    #: Share of first-pass scores the review kept; None when the run wasn't reviewed.
    agreement: float | None
    #: None when no usage was recorded (runs on local models).
    cost_usd: float | None


@dataclass(frozen=True, slots=True)
class History:
    rows: list[Row]
    ungraded: int
    stub: int


def _agreement(run_dir: Path) -> float | None:
    first, review = run_dir / FIRST_FILE, run_dir / REVIEW_FILE
    if not (first.is_file() and review.is_file()):
        return None
    applied = Review.model_validate_json(review.read_text())
    return agreement(load_grades(first), load_grades(run_dir), applied).rate


def collect_history(runs_dir: Path, scenarios: list[Scenario], backlog: Backlog) -> History:
    rows: list[Row] = []
    ungraded = stub = 0
    for run_dir in sorted(p.parent for p in runs_dir.glob(f"*/*/{RUN_FILE}")):
        run = load_run(run_dir)
        if run.stub:
            stub += 1
            continue
        if not (run_dir / GRADES_FILE).is_file():
            ungraded += 1
            continue
        result = tally(run, load_grades(run_dir), scenarios, backlog)
        key = load_key(run_dir.parent).get(run.name, ArmKey())
        manifest = run.manifest
        spent = run.usage()
        rows.append(
            Row(
                started=run.started_at,
                run=f"{run.group}/{run.name}",
                model=key.model or "?",
                arm=key.arm,
                fingerprint=run.prompt_fingerprint,
                measured=(
                    manifest.tier,
                    manifest.profile,
                    manifest.scenario_set,
                    manifest.rubric,
                    manifest.suite_version,
                ),
                function=result.function,
                voice=result.voice,
                stability=result.stability,
                violations=len(result.violations()),
                void=len(result.void()),
                agreement=_agreement(run_dir),
                cost_usd=spent.cost_usd if spent.requests else None,
            )
        )
    rows.sort(key=lambda row: row.started)
    return History(rows, ungraded, stub)


def _num(value: float | None) -> str:
    return "–" if value is None else f"{value:.0f}"


def _pct(value: float | None, digits: int = 0) -> str:
    return "–" if value is None else f"{value:.{digits}%}"


def render_history(history: History) -> str:
    out = ["# Eval history", "", "Function and Voice are out of 100.", ""]
    head = ["Started", "Run", "Model", "Arm", "Prompt", "Function", "Voice", "Stability"]
    head += ["Invariants violated", "Void", "Grader agreement", "Cost"]
    for measured in dict.fromkeys(row.measured for row in history.rows):
        tier, profile, scenario_set, rubric, version = measured
        out += [
            f"## {tier} · {profile} · set `{scenario_set}` · rubric `{rubric}` · suite v{version}",
            "",
            f"| {' | '.join(head)} |",
            f"|{'---|' * len(head)}",
        ]
        for row in (r for r in history.rows if r.measured == measured):
            cells = [row.started, row.run, row.model, row.arm, f"`{row.fingerprint}`"]
            cells += [_num(row.function), _num(row.voice), _pct(row.stability)]
            cells += [str(row.violations), str(row.void), _pct(row.agreement, digits=1)]
            cells.append("–" if row.cost_usd is None else f"${row.cost_usd:.2f}")
            out.append(f"| {' | '.join(cells)} |")
        out.append("")
    if not history.rows:
        out += ["No graded runs yet.", ""]
    out.append(f"Left out: {history.ungraded} ungraded, {history.stub} stub runs.")
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__)
        return 2
    text = render_history(collect_history(RUNS_DIR, load_scenarios(), read_backlog()))
    _ = (RUNS_DIR / HISTORY_FILE).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
