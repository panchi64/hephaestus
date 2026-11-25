"""The committed baseline: one graded run's headline numbers and verdicts, kept in the
repository because run directories are not.

    uv run python -m evals.suite.baseline set <group>/<letter>
    uv run python -m evals.suite.baseline show
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, ConfigDict

from .backlog import read_backlog
from .grades import load_grades
from .record import Manifest, Run, load_run
from .score import Tally, Verdict, baseline_ready, tally
from .spec import load_scenarios, run_path

BASELINE_PATH = Path(__file__).with_name("baseline.json")


class Baseline(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    run: str
    started_at: str
    prompt_fingerprint: str
    manifest: Manifest
    function: float | None
    voice: float | None
    voice_talk: float | None
    voice_work: float | None
    stability: float | None
    debt: int
    verdicts: dict[str, list[Verdict]]


def from_tally(run: Run, t: Tally) -> Baseline:
    return Baseline(
        run=f"{run.group}/{run.name}",
        started_at=run.started_at,
        prompt_fingerprint=run.prompt_fingerprint,
        manifest=run.manifest,
        function=t.function,
        voice=t.voice,
        voice_talk=t.voice_talk,
        voice_work=t.voice_work,
        stability=t.stability,
        debt=t.debt,
        verdicts=t.verdicts(),
    )


def read_baseline(path: Path = BASELINE_PATH) -> Baseline | None:
    return Baseline.model_validate_json(path.read_text()) if path.is_file() else None


def _set(raw: str, path: Path) -> int:
    run_dir = run_path(raw)
    run = load_run(run_dir)
    if run.stub:
        print("A stub run is a plumbing check; it can't be the baseline.")
        return 1
    backlog = read_backlog()
    result = tally(run, load_grades(run_dir), load_scenarios(), backlog)
    if reasons := baseline_ready(result, backlog):
        print(f"Set anyway, but not baseline-ready: {', '.join(reasons)}.")
    baseline = from_tally(run, result)
    _ = path.write_text(baseline.model_dump_json(indent=2) + "\n")
    print(f"baseline → {baseline.run}: Function {baseline.function}, Voice {baseline.voice}")
    return 0


def main(argv: list[str], path: Path = BASELINE_PATH) -> int:
    match argv:
        case ["set", raw]:
            return _set(raw, path)
        case ["show"]:
            found = read_baseline(path)
            print(found.model_dump_json(indent=2) if found else "No baseline set.")
            return 0
        case _:
            print(__doc__)
            return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
