"""Which scenarios a run takes, which of them this instance can serve, and the manifest
that records what the run measured."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from devkit.repo import ROOT
from devkit.seed import seed_version
from evals.drive.instance import Instance

from .record import Manifest
from .spec import (
    SUITE_VERSION,
    Requirement,
    Scenario,
    Tier,
    scenario_set,
    within,
)

_RUBRIC = (Path(__file__).with_name("GRADING.md"), Path(__file__).with_name("lint.py"))


def select(
    scenarios: list[Scenario], *, tier: Tier, only: list[str] | None, areas: list[str] | None
) -> list[Scenario] | str:
    """The scenarios a run takes, or why the selection can't be made. ``only`` names
    scenarios whatever their tier."""
    if only:
        if unknown := sorted(set(only) - {s.id for s in scenarios}):
            return f"Unknown scenario ids: {', '.join(unknown)}"
        scenarios = [s for s in scenarios if s.id in only]
    else:
        scenarios = [s for s in scenarios if within(s.tier, tier)]
    if areas:
        scenarios = [s for s in scenarios if s.area in areas]
    return scenarios or "No scenario matches the selection."


class _Account(BaseModel):
    id: str


_ACCOUNTS: TypeAdapter[list[_Account]] = TypeAdapter(list[_Account])


class _VaultState(BaseModel):
    configured: bool


async def available(driver: Instance, *, stub: bool) -> dict[Requirement, str]:
    """What this instance can't serve, each with what would make it able to."""
    missing: dict[Requirement, str] = {}
    in_vm: tuple[Requirement, ...] = ("vm", "search", "browser")
    if not driver.instance.vm:
        missing.update(dict.fromkeys(in_vm, "start the instance with --with-vm"))
    elif stub:
        missing["browser"] = "the stub can't drive a browser"
    embedding = (await driver.bindings()).get("embedding")
    if embedding is None or embedding.implicit or not embedding.endpoint_ids:
        missing["embedding"] = "bind the embedding role"
    response = await driver.http.get("/mail/accounts")
    if response.is_error or not _ACCOUNTS.validate_json(response.content):
        missing["mail"] = "reseed the instance for its fixture mailbox"
    response = await driver.http.get("/vault/state")
    if response.is_error or not _VaultState.model_validate_json(response.content).configured:
        missing["vault"] = "reseed the instance for its fixture vault"
    return missing


def skip_reason(scenario: Scenario, missing: dict[Requirement, str], *, stub: bool) -> str | None:
    """Why the scenario can't run here, or None."""
    if stub and not scenario.stub:
        return "no stub script"
    lacking: list[Requirement] = [need for need in scenario.requires if need in missing]
    if lacking:
        return f"needs {' and '.join(lacking)} ({missing[lacking[0]]})"
    return None


def rubric_hash() -> str:
    """Changes whenever a grader would score differently: the rubric or the lint rules."""
    digest = hashlib.blake2b(digest_size=6)
    for path in _RUBRIC:
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _commit() -> str:
    try:
        found = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except OSError, subprocess.SubprocessError:
        return ""
    return found.stdout.strip()


def manifest(scenarios: list[Scenario], *, tier: Tier, samples: int, profile: str) -> Manifest:
    return Manifest(
        suite_version=SUITE_VERSION,
        scenario_set=scenario_set(scenarios),
        scenarios={s.id: s.digest() for s in scenarios},
        rubric=rubric_hash(),
        tier=tier,
        samples=samples,
        profile=profile,
        seed_version=seed_version(),
        commit=_commit(),
    )
