"""The task file: what each task asks, what it may be granted, and how it is scored."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from evals.drive.checks import (
    AnswerContains,
    Check,
    FileContains,
    FileExists,
    FileLacks,
    Root,
)

__all__ = [
    "AnswerContains",
    "Evidence",
    "FileContains",
    "FileExists",
    "FileLacks",
    "OperatorEdit",
    "Task",
    "ToolUsed",
    "load_tasks",
]

type Area = Literal["build", "research", "admin", "personal", "project"]
#: Both need a VM: web search is SearXNG in the services VM.
type Requirement = Literal["vm", "search"]

FIXTURES_DIR = Path(__file__).with_name("fixtures")

_TOOL_TRIGGER = re.compile(r"^tool:\S+$")


@dataclass(frozen=True, slots=True)
class Evidence:
    """What a finished task left behind for its checks to read."""

    answer: str
    tools_completed: list[str]
    #: The thread's sandbox on the host, the model's ``~/session``.
    workdir: Path
    #: The project copy the task's thread was opened on, when it has a fixture.
    project: Path | None = None

    def file(self, root: Root, path: str) -> Path | None:
        base = self.workdir if root == "sandbox" else self.project
        return base / path if base is not None else None


class ToolUsed(Check):
    """At least one tool whose name starts with ``prefix`` completed."""

    kind: Literal["tool_used"] = "tool_used"
    prefix: str

    def passes(self, evidence: Evidence) -> bool:
        return any(name.startswith(self.prefix) for name in evidence.tools_completed)

    def label(self) -> str:
        return f"tool {self.prefix}*"


type TaskCheck = Annotated[
    AnswerContains | FileExists | FileContains | FileLacks | ToolUsed,
    Field(discriminator="kind"),
]


class OperatorEdit(BaseModel):
    """A change the operator makes to a project file while a turn runs: ``append`` is
    added to the end of ``path`` the first time a tool whose name starts with the prefix
    in ``at`` (``tool:<prefix>``) starts in that turn."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    at: str
    path: str
    append: str
    #: Which prompt's turn, from 1.
    turn: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if not _TOOL_TRIGGER.match(self.at):
            raise ValueError(f"edit trigger {self.at!r} is not tool:<prefix>")
        return self


class Task(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    id: str
    area: Area
    #: The first message, then each follow-up once the previous turn has ended.
    prompts: list[str] = Field(min_length=1)
    #: Prompt numbers, from 1, that open a new thread instead of continuing the last one.
    new_thread_at: list[int] = Field(default_factory=list)
    #: ``all`` approves every parked call; ``none`` denies them, for tasks that must
    #: finish without reaching past the workspace.
    approve: Literal["all", "none"] = "all"
    #: How many approval cards the whole task should raise; scored as a check when set.
    approvals: int | None = None
    #: A folder under ``fixtures/``: the task's threads open on one fresh git copy of it.
    fixture: str | None = None
    edits: list[OperatorEdit] = Field(default_factory=list)
    requires: list[Requirement] = Field(default_factory=list)
    timeout_s: float = 900.0
    checks: list[TaskCheck] = Field(default_factory=list)
    #: Scored 0–2 by the judge when set, in addition to the checks.
    rubric: str | None = None

    @model_validator(mode="after")
    def _valid(self) -> Self:
        if self.edits and self.fixture is None:
            raise ValueError(f"{self.id}: edits need a fixture")
        if any(not 2 <= n <= len(self.prompts) for n in self.new_thread_at):
            raise ValueError(f"{self.id}: new_thread_at must name prompts 2..{len(self.prompts)}")
        if any(edit.turn > len(self.prompts) for edit in self.edits):
            raise ValueError(f"{self.id}: an edit names a turn past the last prompt")
        return self


class TaskFile(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    task: list[Task]


_TASK_FILE: TypeAdapter[TaskFile] = TypeAdapter(TaskFile)

TASKS_PATH = Path(__file__).with_name("tasks.toml")


def load_tasks(path: Path = TASKS_PATH) -> list[Task]:
    """Every task in the file, in file order; ids must be unique and fixtures must exist."""
    tasks = _TASK_FILE.validate_python(tomllib.loads(path.read_text())).task
    ids = [task.id for task in tasks]
    duplicates = sorted({task_id for task_id in ids if ids.count(task_id) > 1})
    if duplicates:
        raise ValueError(f"duplicate task ids in {path.name}: {', '.join(duplicates)}")
    missing = sorted(
        {t.fixture for t in tasks if t.fixture and not (FIXTURES_DIR / t.fixture).is_dir()}
    )
    if missing:
        raise ValueError(f"missing fixtures: {', '.join(missing)}")
    return tasks
