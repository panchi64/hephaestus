"""Whether each arm of a prompt trial tested anything: a removed sentence must reach a base
arm and never the variant, and an added one must reach the variant. An arm whose edit
didn't land is invalid, whatever it scored."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .record import RUN_FILE, Run, load_run
from .variants import BASE, ArmKey, load_key


@dataclass(frozen=True, slots=True)
class Arm:
    letter: str
    key: ArmKey
    run: Run

    @property
    def label(self) -> str:
        return f"{self.key.arm} ({self.letter})"


def load_arms(group_dir: Path) -> list[Arm]:
    key = load_key(group_dir)
    return [
        Arm(run_dir.name, key.get(run_dir.name, ArmKey()), load_run(run_dir))
        for run_dir in sorted(p for p in group_dir.iterdir() if (p / RUN_FILE).is_file())
    ]


def _seen(run: Run, text: str) -> int:
    """How many samples carried ``text`` in at least one request."""
    return sum(any(text in r.seen for r in sample.requests) for sample in run.samples)


def landing(arms: list[Arm]) -> dict[str, list[str]]:
    """Per variant arm, why its edit didn't land; an empty list means it did."""
    bases = [arm.run for arm in arms if arm.key.arm == BASE]
    problems: dict[str, list[str]] = {}
    for arm in arms:
        if arm.key.arm == BASE:
            continue
        found: list[str] = []
        for probe in arm.key.probes:
            short = probe.text if len(probe.text) <= 60 else f"{probe.text[:57]}…"
            if probe.present and not _seen(arm.run, probe.text):
                found.append(f"added text never sent: {short!r}")
            if not probe.present:
                if _seen(arm.run, probe.text):
                    found.append(f"removed text still sent: {short!r}")
                if not any(_seen(base, probe.text) for base in bases):
                    found.append(f"no base arm sent the removed text: {short!r}")
        problems[arm.label] = found
    return problems
