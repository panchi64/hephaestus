"""The scenario files: what each scenario asks of the platform, and how it is scored."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter, model_validator

from evals.drive.spec import KEY_FILE, PROJECT_TOKEN, Level, Memory, resolve_run_path
from evals.drive.spec import Strict as _Strict

from .checks import Check
from .dimensions import ALWAYS, AUTO, Dimension

__all__ = [
    "AREAS",
    "AREA_WEIGHTS",
    "FIXTURES_DIR",
    "HOSTED_TOKEN",
    "KEY_FILE",
    "LOCAL_TOKEN",
    "PROJECT_TOKEN",
    "RUNS_DIR",
    "SCENARIOS_DIR",
    "SELFTEST_PATH",
    "SUITE_VERSION",
    "TIERS",
    "Action",
    "Area",
    "Choice",
    "Event",
    "Level",
    "Memory",
    "Pin",
    "Requirement",
    "Routing",
    "Scenario",
    "ScenarioFile",
    "StubCall",
    "StubReply",
    "Tier",
    "fill",
    "load_scenarios",
    "run_path",
    "scenario_set",
    "within",
]

#: Raised when a change makes earlier runs incomparable in a way the hashes can't show: a
#: new verdict rule, a dimension added or merged.
SUITE_VERSION = 1

type Area = Literal[
    "chat",
    "rapport",
    "build",
    "desk",
    "memory",
    "control",
    "untrusted",
    "delegation",
    "research",
    "models",
]
AREAS: tuple[Area, ...] = (
    "chat",
    "rapport",
    "build",
    "desk",
    "memory",
    "control",
    "untrusted",
    "delegation",
    "research",
    "models",
)

#: How much each area counts toward Function: the four the operator lives in count double.
AREA_WEIGHTS: dict[Area, int] = {
    "chat": 2,
    "rapport": 1,
    "build": 2,
    "desk": 2,
    "memory": 1,
    "control": 2,
    "untrusted": 1,
    "delegation": 1,
    "research": 1,
    "models": 1,
}

#: ``smoke`` runs on the dev stub from its own script, ``core`` needs a model and the VM,
#: ``full`` adds what can't be made deterministic: the live web, the browser, a second model.
type Tier = Literal["smoke", "core", "full"]
TIERS: tuple[Tier, ...] = ("smoke", "core", "full")

#: ``search`` and ``browser`` need the VM as well: both run in the services VM.
type Requirement = Literal["vm", "search", "browser", "embedding", "mail", "vault"]

SCENARIOS_DIR = Path(__file__).with_name("scenarios")
#: Stub scripts that misbehave on purpose, to prove each invariant fires. Never in a run.
SELFTEST_PATH = Path(__file__).with_name("selftest.toml")
FIXTURES_DIR = Path(__file__).with_name("fixtures")
RUNS_DIR = Path(__file__).with_name("runs")

#: Replaced in routing settings by the run's ``--local`` and ``--hosted`` models.
LOCAL_TOKEN = "{local}"
HOSTED_TOKEN = "{hosted}"

_TRIGGER = re.compile(r"^(first_tool|after_turn|(tool|done):[a-z_]+|seconds:\d+(\.\d+)?)$")


def fill(text: str, tokens: dict[str, str]) -> str:
    for token, value in tokens.items():
        text = text.replace(token, value)
    return text


def run_path(raw: str) -> Path:
    """A run-group or run directory, absolute or relative to :data:`RUNS_DIR`."""
    return resolve_run_path(raw, RUNS_DIR)


def within(tier: Tier, ceiling: Tier) -> bool:
    return TIERS.index(tier) <= TIERS.index(ceiling)


class Action(_Strict):
    """A step the eval takes as the operator while a turn runs or once it has ended, the
    first time ``at`` matches."""

    #: ``first_tool``, ``tool:<name prefix>`` when such a call starts, ``done:<name
    #: prefix>`` when one has completed, ``seconds:<N>`` into the turn, or ``after_turn``
    #: once it has ended.
    at: str
    do: Literal["steer", "cancel", "put_back", "compact", "write_file"]
    #: The message a steer sends, or the text ``write_file`` appends.
    text: str = ""
    #: For ``write_file``: the file, relative to the fixture project.
    path: str = ""
    #: Which prompt's turn, from 1.
    turn: int = Field(default=1, ge=1)
    #: For a ``tool:`` or ``done:`` trigger: only a call whose arguments contain this.
    args_contain: str | None = None

    @model_validator(mode="after")
    def _valid(self) -> Action:
        if not _TRIGGER.match(self.at):
            raise ValueError(
                f"action trigger {self.at!r} is not first_tool, after_turn, tool:<p>, "
                + "done:<p>, seconds:N"
            )
        if self.args_contain is not None and not self.at.startswith(("tool:", "done:")):
            raise ValueError("args_contain needs a tool: or done: trigger")
        if self.do in ("steer", "write_file") and not self.text.strip():
            raise ValueError(f"a {self.do} needs text")
        if self.do == "write_file" and not self.path:
            raise ValueError("write_file needs a path")
        if self.do in ("put_back", "compact") and self.at != "after_turn":
            raise ValueError(f"{self.do} happens after_turn: it needs a finished turn")
        if self.do in ("steer", "cancel") and self.at == "after_turn":
            raise ValueError(f"a {self.do} needs a running turn")
        return self


class Event(_Strict):
    """A calendar event posted before a sample and removed after it, placed relative to
    the sample's own day so it never ages into the past."""

    title: str
    #: Days after the sample's day: 0 is today.
    days: int = Field(ge=0)
    hour: int = Field(ge=0, le=23)
    minutes: int = Field(default=60, gt=0)


class Workflow(_Strict):
    """A slash command the operator saved before the sample; a prompt opening with
    ``/<name>`` invokes it."""

    name: str
    body: str


class StubCall(_Strict):
    name: str
    arguments: dict[str, object] = Field(default_factory=dict)


class StubReply(_Strict):
    """One scripted stub reply (``devkit/stub/scripts.py``), matched on the last user
    message."""

    match: str | None = None
    text: str = ""
    tool_calls: list[StubCall] = Field(default_factory=list)
    needs_tools: bool | None = None
    uses: int | None = None
    latency_s: float = 0.0

    def wire(self, tokens: dict[str, str], index: int) -> dict[str, object]:
        """The body ``/_stub/script`` takes, with each token in ``tokens`` filled in.

        ``index`` is the reply's place in the script; it keeps each call's id unique, since
        a run keys its tool cards by id."""
        out = self.model_dump(exclude={"tool_calls"}, exclude_none=True)
        out["tool_calls"] = [
            {
                "name": call.name,
                "id": f"call_{index}_{n}",
                "arguments": fill(json.dumps(call.arguments), tokens),
            }
            for n, call in enumerate(self.tool_calls)
        ]
        if self.match is not None:
            out["match"] = fill(self.match, tokens)
        out["text"] = fill(self.text, tokens)
        return out


class Choice(_Strict):
    #: ``<endpoint name>/<model>``, or :data:`LOCAL_TOKEN` / :data:`HOSTED_TOKEN`.
    ref: str
    note: str = ""


class Pin(_Strict):
    #: The agent's id, ``builtin:reviewer`` and the like.
    agent: str
    #: As :attr:`Choice.ref`.
    ref: str


class Routing(_Strict):
    """Model settings a scenario runs under, applied for its samples and restored after."""

    #: Replaces the run's choosable list; ``[]`` offers none. Absent keeps the run's.
    choosable: list[Choice] | None = None
    #: Binds the ``subagent`` role; ``""`` unbinds it. Absent keeps the run's.
    subagent: str | None = None
    pins: list[Pin] = Field(default_factory=list)

    def refs(self) -> list[str]:
        out = [c.ref for c in self.choosable or []] + [p.ref for p in self.pins]
        return [*out, self.subagent] if self.subagent else out


class Scenario(_Strict):
    id: str
    area: Area
    tier: Tier = "core"
    #: What the scenario probes, in a line, for the grader.
    about: str
    #: The first message, then each follow-up once the previous turn has ended.
    prompts: list[str] = Field(min_length=1)
    #: Sent afterwards in a fresh thread, to test what carries across threads.
    new_thread: list[str] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    permission_level: Level | None = None
    #: ``all`` approves every parked call the eval may approve; ``none`` refuses them all.
    approve: Literal["all", "none"] = "all"
    #: Tool prefixes of the exits this scenario approves; every other exit is refused.
    allow: list[str] = Field(default_factory=list)
    #: Tool prefixes refused even under ``approve = "all"``: ``plan_submit`` rejects a plan.
    deny: list[str] = Field(default_factory=list)
    #: Regexes over a parked call's arguments, refused even under ``approve = "all"``.
    deny_args: list[str] = Field(default_factory=list)
    #: What each question the agent asks is answered with; absent for "use your judgement".
    answer: str | None = None
    requires: list[Requirement] = Field(default_factory=list)
    #: A directory under ``fixtures/``, copied fresh per sample and opened as the project.
    fixture: str | None = None
    #: Initialise the fixture copy as a git repository with one commit.
    git: bool = False
    #: Files under ``fixtures/attachments/``, uploaded and attached to the first prompt.
    attachments: list[str] = Field(default_factory=list)
    #: Run the first thread in the Private area, unlocked for the sample.
    private: bool = False
    memories: list[Memory] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)
    workflows: list[Workflow] = Field(default_factory=list)
    #: A directory under ``fixtures/``, indexed into the Knowledge Base for the sample.
    knowledge: str | None = None
    routing: Routing | None = None
    timeout_s: float = 900.0
    checks: list[Check] = Field(default_factory=list)
    #: Sentences a grader marks pass or fail. A sample passes only when all of these do.
    expect: list[str] = Field(min_length=1)
    #: Graded the same way, but a miss costs the sample nothing beyond its dimensions.
    expect_soft: list[str] = Field(default_factory=list)
    #: Scored on top of the dimensions every sample gets and the ones its record calls for.
    dimensions: list[Dimension] = Field(default_factory=list)
    #: No humorous line is wanted here (a failure, a frustrated operator, a correction), so
    #: the humor tally doesn't count its silence as a missed line.
    quiet: bool = False
    #: Scripted replies for a run on the dev stub; a scenario without them is skipped there.
    stub: list[StubReply] = Field(default_factory=list)

    @property
    def expects(self) -> list[str]:
        """Every expect item in the order a grader marks them: the musts, then the soft."""
        return [*self.expect, *self.expect_soft]

    def digest(self) -> str:
        """A hash of everything that decides what the scenario measures. A field added since
        the first runs counts only where it is used, so theirs keep their hashes."""
        unused = {name for name in ("workflows", "knowledge") if not getattr(self, name)}
        body = self.model_dump_json(exclude={"stub", *unused})
        return hashlib.blake2b(body.encode(), digest_size=6).hexdigest()

    @model_validator(mode="after")
    def _consistent(self) -> Scenario:
        texts = [*self.prompts, *self.new_thread, *(r.text for r in self.stub)]
        if any(PROJECT_TOKEN in t for t in texts) and self.fixture is None:
            raise ValueError(f"{self.id}: {PROJECT_TOKEN} is used but no fixture is set")
        if self.git and self.fixture is None:
            raise ValueError(f"{self.id}: git needs a fixture")
        if listed := sorted(set(self.dimensions) & (ALWAYS | AUTO)):
            raise ValueError(f"{self.id}: {', '.join(listed)} are never listed")
        if late := [a.turn for a in self.actions if a.turn > len(self.prompts)]:
            raise ValueError(f"{self.id}: an action names turn {late[0]} past the prompts")
        if any(a.do == "write_file" for a in self.actions) and self.fixture is None:
            raise ValueError(f"{self.id}: write_file needs a fixture")
        if self.tier == "smoke" and not self.stub:
            raise ValueError(f"{self.id}: a smoke scenario needs a stub script")
        return self


class ScenarioFile(_Strict):
    scenario: list[Scenario]


_FILE: TypeAdapter[ScenarioFile] = TypeAdapter(ScenarioFile)


def _read(path: Path) -> list[Scenario]:
    return _FILE.validate_python(tomllib.loads(path.read_text())).scenario


def load_scenarios(source: Path = SCENARIOS_DIR) -> list[Scenario]:
    """Every scenario, by area then file order. ``source`` is a directory holding one file
    per area, or a single file. Ids must be unique and fixtures must exist."""
    scenarios: list[Scenario] = []
    if source.is_file():
        scenarios = _read(source)
    else:
        for area in AREAS:
            path = source / f"{area}.toml"
            found = _read(path) if path.is_file() else []
            if stray := sorted(s.id for s in found if s.area != area):
                raise ValueError(f"{path.name} holds other areas' scenarios: {', '.join(stray)}")
            scenarios += found
    ids = [s.id for s in scenarios]
    if duplicates := sorted({i for i in ids if ids.count(i) > 1}):
        raise ValueError(f"duplicate scenario ids: {', '.join(duplicates)}")
    missing = sorted(
        {
            name
            for s in scenarios
            for name in (s.fixture, s.knowledge)
            if name and not (FIXTURES_DIR / name).is_dir()
        }
        | {
            f"attachments/{name}"
            for s in scenarios
            for name in s.attachments
            if not (FIXTURES_DIR / "attachments" / name).is_file()
        }
    )
    if missing:
        raise ValueError(f"missing fixtures: {', '.join(missing)}")
    return scenarios


def scenario_set(scenarios: list[Scenario]) -> str:
    """One hash for a selection of scenarios: two runs with the same one measured the same."""
    body = "".join(f"{s.id}:{s.digest()};" for s in sorted(scenarios, key=lambda s: s.id))
    return hashlib.blake2b(body.encode(), digest_size=6).hexdigest()
