"""Validate a run's ``grades.json`` against the schema, the run and the scenarios it grades.

uv run python -m evals.suite.check <group>/<letter> [...]
"""

from __future__ import annotations

import sys
from collections.abc import Collection

from pydantic import ValidationError

from .backlog import read_backlog
from .grades import Grades, load_grades
from .lint import CAP, CAPS
from .record import Run, load_run
from .spec import Scenario, load_scenarios, run_path


def _lint(grades: Grades, run: Run) -> list[str]:
    """Every raised rule needs a ruling, and a confirmed one holds its dimension down."""
    out: list[str] = []
    raised = {(s.scenario, s.sample): s.lint_rules() for s in run.samples}
    ruled = {(r.scenario, r.sample, r.rule) for r in grades.lint}
    for (scenario, sample), rules in raised.items():
        for rule in sorted(rules):
            if (scenario, sample, rule) not in ruled:
                out.append(f"{scenario} #{sample}: lint `{rule}` has no ruling")
    for scenario, sample, rule in sorted(ruled):
        if rule not in raised.get((scenario, sample), set()):
            out.append(f"{scenario} #{sample}: a ruling on `{rule}`, which was never raised")
    scores = {
        (s.id, sample.sample): sample.dimensions for s in grades.scenarios for sample in s.samples
    }
    for key, rules in grades.confirmed().items():
        for rule in sorted(rules):
            dimension = CAPS.get(rule)
            scored = scores.get(key, {}).get(dimension) if dimension else None
            if scored is not None and scored.score > CAP:
                out.append(
                    f"{key[0]} #{key[1]}: `{dimension}` scores {scored.score} with `{rule}` "
                    + f"confirmed, which caps it at {CAP}"
                )
    return out


def _humor(grades: Grades, run: Run, graded: set[tuple[str, int]]) -> list[str]:
    out: list[str] = []
    replies = run.replies()
    scores = {
        (s.id, sample.sample): humor.score
        for s in grades.scenarios
        for sample in s.samples
        if (humor := sample.dimensions.get("humor")) is not None
    }
    for line in grades.humor:
        key = (line.scenario, line.sample)
        where = f"humor {line.scenario} #{line.sample}"
        if key not in graded:
            out.append(f"{where}: not a graded sample")
            continue
        if line.reply > replies.get(key, 0):
            out.append(f"{where}: reply {line.reply} past the sample's last")
        if line.faults and scores.get(key) == 3:
            out.append(f"{where}: a line with faults {line.faults} under a humor score of 3")
    return out


def problems(
    grades: Grades, run: Run, scenarios: list[Scenario], backlog_ids: Collection[str] = ()
) -> list[str]:
    """Every way the grades disagree with what the run recorded, the scenarios ask and the
    backlog holds."""
    out: list[str] = []
    if grades.prompt_fingerprint != run.prompt_fingerprint:
        out.append("prompt_fingerprint does not match the run's")
    by_id = {s.id: s for s in scenarios}
    records = {(s.scenario, s.sample): s for s in run.samples}
    graded: set[tuple[str, int]] = set()
    for scenario_grade in grades.scenarios:
        scenario = by_id.get(scenario_grade.id)
        if scenario is None:
            out.append(f"{scenario_grade.id}: not a scenario")
            continue
        for sample in scenario_grade.samples:
            where = f"{scenario.id} #{sample.sample}"
            record = records.get((scenario.id, sample.sample))
            if record is None:
                out.append(f"{where}: graded but not recorded")
                continue
            graded.add((scenario.id, sample.sample))
            wanted = set(record.graded(scenario.dimensions))
            if set(sample.dimensions) != wanted:
                out.append(f"{where}: dimensions {sorted(sample.dimensions)} != {sorted(wanted)}")
            if len(sample.expect) != len(scenario.expects):
                out.append(
                    f"{where}: {len(sample.expect)} expect results for "
                    + f"{len(scenario.expects)} items"
                )
    for issue in grades.issues:
        if (issue.scenario, issue.sample) not in records:
            out.append(f"issue {issue.title!r}: {issue.scenario} #{issue.sample} wasn't recorded")
        if issue.kind == "behavior" and not (issue.gap.strip() and issue.principle):
            out.append(f"issue {issue.title!r}: a behavior issue needs `gap` and `principle`")
        if issue.recurs is not None and issue.recurs not in backlog_ids:
            out.append(f"issue {issue.title!r}: recurs names {issue.recurs}, not in the backlog")
    out += _lint(grades, run)
    out += _humor(grades, run, graded)
    out += [f"{sid} #{n}: recorded but not graded" for sid, n in sorted(set(records) - graded)]
    return out


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    scenarios = load_scenarios()
    backlog_ids = frozenset(e.id for e in read_backlog().entries)
    failed = False
    for raw in argv:
        run_dir = run_path(raw)
        try:
            grades = load_grades(run_dir)
        except (OSError, ValidationError) as exc:
            print(f"{run_dir}: {exc}")
            failed = True
            continue
        found = problems(grades, load_run(run_dir), scenarios, backlog_ids)
        failed = failed or bool(found)
        print(f"{run_dir}: {'ok' if not found else f'{len(found)} problems'}")
        for problem in found:
            print(f"  - {problem}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
