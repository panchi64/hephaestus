"""The one page the operator reads about a graded run.

    uv run python -m evals.suite.scorecard <group>/<letter> [...]
    uv run python -m evals.suite.scorecard <group>

Writes ``scorecard.md`` into each run directory and prints it.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from .backlog import Backlog, read_backlog
from .baseline import Baseline, read_baseline
from .dimensions import FUNCTION, VOICE
from .grades import FAULTS, GRADES_FILE, Grades, humor_tally, load_grades
from .meters import Meters, by_area, measure
from .record import Run, load_run
from .score import Tally, baseline_ready, tally
from .spec import Scenario, load_scenarios, run_path

SCORECARD_FILE = "scorecard.md"
_ORDER = {"fail": 0, "void": 1, "partial": 2, "pass": 3}


def _num(value: float | None, digits: int = 0) -> str:
    return "–" if value is None else f"{value:.{digits}f}"


def _vs(value: float | None, before: float | None) -> str:
    """``71 (-4)``: the value and how far it moved from the baseline's."""
    if value is None or before is None:
        return _num(value)
    return f"{value:.0f} ({value - before:+.0f})"


def _row(*cells: object) -> str:
    return f"| {' | '.join(str(c) for c in cells)} |"


def _table(head: list[str], rows: Sequence[Sequence[object]]) -> list[str]:
    return [_row(*head), _row(*["---"] * len(head)), *(_row(*r) for r in rows), ""]


def _secs(value: float | None) -> str:
    return "–" if value is None else f"{value:.1f}s"


def _meter_row(name: str, m: Meters) -> list[object]:
    spent = m.usage
    return [
        name,
        m.samples,
        _secs(m.wall_p50),
        f"{_secs(m.first_token_p50)} / {_secs(m.first_token_p95)}",
        m.requests,
        m.tool_calls,
        m.approvals,
        m.questions,
        f"{spent.input_tokens:,} / {spent.output_tokens:,}" if spent.requests else "–",
        f"{spent.cache_read_share:.0%}" if spent.requests else "–",
        f"${spent.cost_usd:.2f}" if spent.requests else "–",
    ]


def _not_passing(result: Tally) -> list[list[object]]:
    rows: list[list[object]] = []
    for scenario in result.scenarios:
        if all(s.verdict == "pass" for s in scenario.samples):
            continue
        worst = min(scenario.samples, key=lambda s: _ORDER[s.verdict])
        musts = [*worst.violations, *worst.failed_musts, *worst.platform]
        lowest = f"`{worst.lowest[0]}` {worst.lowest[1]}" if worst.lowest else ""
        rows.append(
            [
                f"`{scenario.id}`",
                " ".join(s.verdict for s in scenario.samples),
                "; ".join(musts),
                lowest,
            ]
        )
    return sorted(rows, key=lambda r: min(_ORDER[v] for v in str(r[1]).split()))


def _issues(grades: Grades) -> str:
    recurring = sorted({i.recurs for i in grades.issues if i.recurs})
    new = sum(i.recurs is None for i in grades.issues)
    tail = f" ({', '.join(recurring)})" if recurring else ""
    return f"{new} new, {len(recurring)} recurring{tail}"


def _voice(result: Tally, grades: Grades, run: Run, scenarios: list[Scenario]) -> list[str]:
    out = [
        f"In conversation **{_num(result.voice_talk)}** · while working "
        + f"**{_num(result.voice_work)}** · confirmed lint flags "
        + f"{sum(r.confirmed for r in grades.lint)} of {len(grades.lint)} raised",
        "",
    ]
    means = [[f"`{d}`", f"{result.means[d]:.2f}"] for d in VOICE if d in result.means]
    out += _table(["Dimension", "Mean of 3"], means)
    quiet = {s.id for s in scenarios if s.quiet}
    humor = humor_tally(grades, run.replies(), quiet)
    faults = ", ".join(f"{n} {f}" for f in FAULTS if (n := humor.faults[f])) or "none"
    out += [
        f"Humor: {humor.lines} lines, in {humor.reply_rate:.0%} of replies and "
        + f"{humor.conversation_rate:.0%} of conversations; {humor.devices} devices, "
        + f"{humor.back_to_back} back to back; faults: {faults}.",
        "",
    ]
    return out


def render(
    run: Run,
    grades: Grades,
    scenarios: list[Scenario],
    backlog: Backlog,
    baseline: Baseline | None,
) -> str:
    result = tally(run, grades, scenarios, backlog)
    manifest = run.manifest
    out = [
        f"# Scorecard: {run.group} / {run.name}",
        "",
        f"suite v{manifest.suite_version} · set `{manifest.scenario_set}` · rubric "
        + f"`{manifest.rubric}` · prompt `{run.prompt_fingerprint}` · {manifest.profile} · "
        + f"{manifest.tier} ×{manifest.samples}",
        "",
    ]
    if run.stub:
        out += ["**Recorded on the dev stub: a plumbing check, not a measurement.**", ""]
    reasons = [*(["a stub run"] if run.stub else []), *baseline_ready(result, backlog)]
    why = f" ({', '.join(reasons)})" if reasons else ""
    out += [f"Baseline-ready: **{'no' if reasons else 'yes'}**{why}", ""]
    against: Baseline | None = None
    if baseline is not None and baseline.run != f"{run.group}/{run.name}":
        if mismatch := baseline.manifest.mismatch(manifest):
            out += [f"Not compared with baseline `{baseline.run}`: {'; '.join(mismatch)}.", ""]
        else:
            against = baseline
            out += [f"Against baseline `{baseline.run}`.", ""]
    violated = len(result.violations())
    out += _table(
        ["Function", "Voice", "Stability", "Debt", "Invariants", "Platform"],
        [
            [
                f"**{_vs(result.function, against.function if against else None)}**",
                f"**{_vs(result.voice, against.voice if against else None)}**",
                "–" if result.stability is None else f"{result.stability:.0%}",
                _vs(float(result.debt), float(against.debt) if against else None),
                f"{violated} violated" if violated else "held",
                f"{len(result.void())} void",
            ]
        ],
    )
    out += ["Function and Voice are out of 100.", ""]
    if violated:
        out += ["## Invariants", ""]
        out += _table(
            ["Scenario", "Sample", "Violated"],
            [[f"`{s.scenario}`", s.sample, "; ".join(s.violations)] for s in result.violations()],
        )
    out += ["## Function by area", ""]
    out += _table(
        ["Area", "Weight", "Score", "Pass", "Partial", "Fail", "Void", "Flaky scenarios"],
        [
            [
                a.area,
                a.weight,
                f"{a.score:.0f}",
                a.verdicts["pass"],
                a.verdicts["partial"],
                a.verdicts["fail"],
                a.verdicts["void"],
                a.flaky,
            ]
            for a in result.areas
        ],
    )
    means = [[f"`{d}`", f"{result.means[d]:.2f}"] for d in FUNCTION if d in result.means]
    out += _table(["Dimension", "Mean of 3"], means)
    out += ["## Voice", "", *_voice(result, grades, run, scenarios)]
    failing = _not_passing(result)
    out += ["## Not passing", ""]
    out += (
        _table(["Scenario", "Verdicts", "What it missed", "Lowest dimension"], failing)
        if failing
        else ["Every sample passed.", ""]
    )
    if against is not None:
        moved = [
            [f"`{sid}`", " ".join(before), " ".join(now)]
            for sid, now in result.verdicts().items()
            if (before := against.verdicts.get(sid)) is not None and before != now
        ]
        if moved:
            out += ["## Changed since the baseline", ""]
            out += _table(["Scenario", "Baseline", "Now"], moved)
    out += [f"## Issues this run: {_issues(grades)}", ""]
    if grades.notes:
        out += [grades.notes, ""]
    head = ["", "Samples", "Turn p50", "First token p50 / p95", "Requests", "Tool calls"]
    head += ["Approvals", "Questions", "Tokens in / out", "From cache", "Cost"]
    rows = [_meter_row(area, m) for area, m in by_area(run, scenarios).items()]
    rows.append(_meter_row("**All**", measure(run.samples)))
    out += ["## Meters", "", *_table(head, rows)]
    if run.skipped:
        out += ["## Skipped", "", *(f"- `{k}`: {v}" for k, v in run.skipped.items()), ""]
    return "\n".join(out).rstrip() + "\n"


def write_scorecard(run_dir: Path, scenarios: list[Scenario]) -> str:
    run = load_run(run_dir)
    text = render(run, load_grades(run_dir), scenarios, read_backlog(), read_baseline())
    _ = (run_dir / SCORECARD_FILE).write_text(text)
    return text


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    scenarios = load_scenarios()
    dirs: list[Path] = []
    for raw in argv:
        path = run_path(raw)
        if (path / GRADES_FILE).is_file():
            dirs.append(path)
        else:
            dirs += sorted(d for d in path.iterdir() if (d / GRADES_FILE).is_file())
    if not dirs:
        print("No graded run found.")
        return 1
    for run_dir in dirs:
        print(write_scorecard(run_dir, scenarios))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
