"""``project_commit`` with nothing to stage answers as a no-op, not a failure."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

import tools.projects as projects
from runs import Run, RunStream
from tools.deps import RunDeps


@dataclass(frozen=True)
class _Place:
    kind: str = "projects"
    path: str = "/projects/demo"


@dataclass(frozen=True)
class _Mount:
    root: Path
    place: _Place = field(default_factory=_Place)
    project_id: str = "p1"
    writable: bool = True


@dataclass(frozen=True)
class _Home:
    mounted: _Mount
    default: str = "/projects/demo"

    def mount(self, _place: object) -> _Mount:
        return self.mounted


async def test_a_clean_checkout_is_a_plain_note(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    home = _Home(_Mount(root=tmp_path))

    async def resolve(_deps: RunDeps) -> _Home:
        return home

    async def keep(_deps: RunDeps, _mounts: object) -> None:
        return None

    async def commit(_root: Path, _message: str, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(projects, "resolve_run_home", resolve)
    monkeypatch.setattr(projects, "checkpoint", keep)
    monkeypatch.setattr(projects, "commit_checkout", commit)
    run = Run(id="r", kind="chat", owner_id="operator", stream=RunStream())
    ctx = RunContext(
        deps=RunDeps(run=run, owner_id="operator"), model=TestModel(), usage=RunUsage()
    )

    tool = projects.project_toolset().tools["commit"]
    result = cast(object, await tool.function(ctx, "Added a thing"))

    assert result == "Nothing was committed: there are no changes to stage."
