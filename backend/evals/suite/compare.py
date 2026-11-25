"""Graded runs side by side: every run of one group, or two runs from anywhere.

    uv run python -m evals.suite.compare <group>
    uv run python -m evals.suite.compare <group>/A <group>/B [--common]

Two runs are compared only when they measured the same thing: the same suite version,
scenario set, rubric, tier and profile. ``--common`` allows a different scenario set or
tier and compares over the scenarios both runs measured in the same form; the report
says so. What differs otherwise (model, prompt, arm) is named as what the comparison shows.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from .arms import landing, load_arms
from .backlog import Backlog, read_backlog
from .dimensions import DIMENSIONS
from .grades import GRADES_FILE, load_grades
from .record import Manifest, Run, load_run
from .score import Tally, tally
from .spec import Scenario, load_scenarios, run_path
from .variants import ArmKey, load_key

#: What ``--common`` excuses: both follow from running a different selection.
_EXCUSED = ("scenario set", "tier")


@dataclass(frozen=True, slots=True)
class Compared:
    name: str
    model: str
    arm: str
    run: Run
    tally: Tally


class Incomparable(ValueError):
    """The runs measured different things."""


def _blockers(first: Manifest, other: Manifest, common: bool) -> list[str]:
    found = first.mismatch(other)
    return [m for m in found if not (common and m.startswith(_EXCUSED))]


def load_runs(
    dirs: list[Path], scenarios: list[Scenario], backlog: Backlog, *, common: bool
) -> tuple[list[Compared], set[str] | None]:
    """The runs scored for comparison, with the scenarios they were kept to under
    ``common``. Raises :class:`Incomparable` when they can't be set side by side."""
    runs = [load_run(d) for d in dirs]
    first = runs[0].manifest
    for run in runs[1:]:
        if blockers := _blockers(first, run.manifest, common):
            raise Incomparable(
                f"{runs[0].group}/{runs[0].name} and {run.group}/{run.name} differ in "
                + "; ".join(blockers)
            )
    only: set[str] | None = None
    if common and any(first.mismatch(run.manifest) for run in runs[1:]):
        only = set(first.scenarios)
        for run in runs[1:]:
            only &= first.shared(run.manifest)
        if not only:
            raise Incomparable("the runs share no scenario in the same form")
    out: list[Compared] = []
    for run_dir, run in zip(dirs, runs, strict=True):
        key = load_key(run_dir.parent).get(run.name, ArmKey())
        out.append(
            Compared(
                name=f"{run.group}/{run.name}",
                model=key.model or "?",
                arm=key.arm,
                run=run,
                tally=tally(run, load_grades(run_dir), scenarios, backlog, only),
            )
        )
    return out, only


def _num(value: float | None) -> str:
    return "–" if value is None else f"{value:.0f}"


def _row(*cells: object) -> str:
    return f"| {' | '.join(str(c) for c in cells)} |"


def _delta(values: list[float | None]) -> list[str]:
    """The change from the first run to the second, for a pair."""
    if len(values) != 2 or values[0] is None or values[1] is None:
        return []
    return [f"{values[1] - values[0]:+.0f}"]


def _variables(runs: list[Compared]) -> list[str]:
    out: list[str] = []
    for label, values in (
        ("model", [r.model for r in runs]),
        ("prompt", [r.run.prompt_fingerprint for r in runs]),
        ("arm", [r.arm for r in runs]),
    ):
        if len(set(values)) > 1:
            out.append(f"{label} ({' vs '.join(f'`{v}`' for v in values)})")
    return out


def report(runs: list[Compared], only: set[str] | None, arm_problems: dict[str, list[str]]) -> str:
    names = [r.name for r in runs]
    pair = ["Δ"] if len(runs) == 2 else []
    out = [f"# Comparison: {' vs '.join(names)}", ""]
    if only is not None:
        out += [f"> Partial comparison: the {len(only)} scenarios both runs measured.", ""]
    varied = _variables(runs)
    out += [
        "What differs: "
        + (", ".join(varied) if varied else "nothing recorded; sampling noise")
        + ".",
        "",
    ]
    for label, problems in arm_problems.items():
        verdict = "landed" if not problems else "INVALID: " + "; ".join(problems)
        out.append(f"- arm {label}: {verdict}")
    if arm_problems:
        out.append("")
    head = ["", *names, *pair]
    out += [_row(*head), _row(*["---"] * len(head))]
    for label, values in (
        ("**Function**", [r.tally.function for r in runs]),
        ("**Voice**", [r.tally.voice for r in runs]),
        ("Voice in conversation", [r.tally.voice_talk for r in runs]),
        ("Voice while working", [r.tally.voice_work for r in runs]),
    ):
        out.append(_row(label, *map(_num, values), *_delta(values)))
    blank = [""] if pair else []
    stability = ["–" if (s := r.tally.stability) is None else f"{s:.0%}" for r in runs]
    out.append(_row("Stability", *stability, *blank))
    out.append(_row("Invariants violated", *(len(r.tally.violations()) for r in runs), *blank))
    out.append(_row("Void samples", *(len(r.tally.void()) for r in runs), *blank))
    out += ["", "## Function by area", "", _row("Area", *names, *pair)]
    out.append(_row(*["---"] * (len(names) + 1 + len(pair))))
    areas = list(dict.fromkeys(a.area for r in runs for a in r.tally.areas))
    for area in areas:
        scores: list[float | None] = [
            next((a.score for a in r.tally.areas if a.area == area), None) for r in runs
        ]
        out.append(_row(area, *map(_num, scores), *_delta(scores)))
    out += ["", "## Dimension means (of 3)", "", _row("Dimension", *names)]
    out.append(_row(*["---"] * (len(names) + 1)))
    for dimension in DIMENSIONS:
        means = [r.tally.means.get(dimension) for r in runs]
        if any(m is not None for m in means):
            out.append(_row(f"`{dimension}`", *("–" if m is None else f"{m:.2f}" for m in means)))
    out += ["", "## Verdicts that differ", ""]
    verdicts = [r.tally.verdicts() for r in runs]
    differing = [
        _row(f"`{sid}`", *(" ".join(v.get(sid, [])) or "–" for v in verdicts))
        for sid in dict.fromkeys(sid for v in verdicts for sid in v)
        if len({tuple(v.get(sid, [])) for v in verdicts}) > 1
    ]
    if differing:
        out += [_row("Scenario", *names), _row(*["---"] * (len(names) + 1)), *differing]
    else:
        out.append("None.")
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    common = "--common" in argv
    args = [a for a in argv if a != "--common"]
    if len(args) not in (1, 2):
        print(__doc__)
        return 2
    if len(args) == 1:
        group = run_path(args[0])
        dirs = sorted(d for d in group.iterdir() if (d / GRADES_FILE).is_file())
        arm_problems = landing(load_arms(group))
    else:
        dirs = [run_path(a) for a in args]
        arm_problems = {}
    if len(dirs) < 2:
        print("Need at least two graded runs.")
        return 2
    try:
        runs, only = load_runs(dirs, load_scenarios(), read_backlog(), common=common)
    except Incomparable as exc:
        print(f"Not comparable: {exc}.")
        if not common:
            print("Pass --common to compare over the scenarios both runs measured.")
        return 1
    print(report(runs, only, arm_problems))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
