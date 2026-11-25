"""Builders for the eval suite's own tests: a scenario, a run and its manifest, offline."""

from __future__ import annotations

from evals.drive.timeline import Text, Tool, Turn
from evals.suite.record import Manifest, Run, Sample
from evals.suite.spec import Scenario


def scenario(scenario_id: str = "s", /, **fields: object) -> Scenario:
    base: dict[str, object] = {
        "id": scenario_id,
        "area": "chat",
        "about": "a",
        "prompts": ["p"],
        "expect": ["e"],
    }
    return Scenario.model_validate({**base, **fields})


def manifest(**fields: object) -> Manifest:
    base: dict[str, object] = {
        "suite_version": 1,
        "scenario_set": "set1",
        "scenarios": {},
        "rubric": "rub1",
        "tier": "core",
        "samples": 1,
    }
    return Manifest.model_validate({**base, **fields})


def run(*samples: Sample, name: str = "A", stub: bool = False, **fields: object) -> Run:
    base: dict[str, object] = {
        "group": "g",
        "name": name,
        "started_at": "2026-11-25 10:00 UTC",
        "prompt_fingerprint": "abc",
        "stub": stub,
        "manifest": manifest(),
        "samples": list(samples),
    }
    return Run.model_validate({**base, **fields})


def reply(text: str, *, prompt: str = "p", tools: tuple[str, ...] = ()) -> Turn:
    """A finished turn: each named tool ran fine, then ``text`` was the reply."""
    calls = [Tool(tool_call_id=f"t{i}", name=name, status="ok") for i, name in enumerate(tools)]
    return Turn(prompt=prompt, segments=[*calls, Text(text=text)], ended="done")
