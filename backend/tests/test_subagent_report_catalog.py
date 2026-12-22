"""What a spawned agent's requests carry once its report is filed.

The request after the report keeps the tools and the capability catalog the report's own
request carried, so nothing in it reads as news; every call in it fails.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pydantic_ai import DeferredToolRequests, FunctionToolset
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from agent.factory import TurnAgent, build_agent
from core.container import ServiceContainer
from runs import Run, RunStream
from services.skills.library import write_skills
from services.subagents import ChildWorktree, FiledReport, SubagentLauncher
from tools import RunDeps
from tools.ask import ask_toolset
from tools.code_mode_marks import RUN_CODE
from tools.report import report_toolset
from tools.tasks import tasks_toolset

from .test_skills_tools import OWNER, library_folders, publish_skill, skill_caps, skill_store

_CATALOG = "can be loaded using the `load_capability` tool"
#: A call that would otherwise park the run for the operator.
_QUESTION = {
    "header": "Host",
    "question": "Which host?",
    "options": [{"label": "a"}, {"label": "b"}],
}

type Step = Callable[[int], list[ToolCallPart | TextPart]]


class _Launcher:
    def __init__(self) -> None:
        self.filed: list[FiledReport] = []

    async def working_children(self, _owner_id: str, _conversation_id: str) -> list[str]:
        return []

    async def may_end_unreported(self, _owner: str, _conversation_id: str, _run_id: str) -> bool:
        return False

    async def file_report(
        self, _owner_id: str, _conversation_id: str, _run_id: str, report: FiledReport
    ) -> str:
        self.filed.append(report)
        return "main"

    async def worktrees(self, _owner_id: str, _conversation_id: str) -> list[ChildWorktree]:
        return []


async def _caps(tmp_path: Path, launcher: _Launcher | None = None) -> ServiceContainer:
    store = await skill_store()
    _ = await publish_skill(store)
    folders = library_folders(tmp_path)
    _ = await write_skills(folders.skills, OWNER, store, None, None)
    caps = skill_caps(store, folders)
    caps.add(launcher or _Launcher(), as_type=SubagentLauncher)
    return caps


def _probe(ran: list[str]) -> FunctionToolset[RunDeps]:
    """A read, and an exit that Auto would park for approval; each records that it ran."""
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain(metadata={"reach": "read"})
    def look(name: str) -> str:
        ran.append(f"look {name}")
        return "seen"

    @toolset.tool_plain(metadata={"reach": "exit"})
    def launch(what: str) -> str:
        ran.append(f"launch {what}")
        return "launched"

    return toolset


def _agent(
    step: Step, seen: list[tuple[list[ModelMessage], list[str]]], ran: list[str] | None = None
) -> TurnAgent:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append((list(messages), sorted(t.name for t in info.function_tools)))
        return ModelResponse(parts=list(step(len(seen))))

    # A dormant group gives the catalog a search surface the gate could take away.
    return build_agent(
        FunctionModel(respond),
        spawned=True,
        categories={
            "subagent": report_toolset(),
            "ask": ask_toolset(),
            "tasks": tasks_toolset(),
            "x": _probe([] if ran is None else ran),
        },
        dormant={"tasks": "the turn's checklist"},
    )


def _returns(seen: list[tuple[list[ModelMessage], list[str]]], request: int) -> list[str]:
    """What each call answered by request ``request`` (1-based) got back."""
    last = seen[request - 1][0][-1]
    assert isinstance(last, ModelRequest)
    return [str(part.content) for part in last.parts if isinstance(part, ToolReturnPart)]


def _deps(caps: ServiceContainer, *, reported: bool = False) -> RunDeps:
    run = Run(id="r", kind="wake", owner_id=OWNER, stream=RunStream(), conversation_id="c")
    deps = RunDeps(run=run, owner_id=OWNER, conversation_id="c", caps=caps, reports_to_parent=True)
    deps.reported = reported
    return deps


def _report(status: str) -> ToolCallPart:
    return ToolCallPart("subagent_report", {"status": status, "report": "r"})


def _catalog_parts(message: ModelMessage) -> list[str]:
    assert isinstance(message, ModelRequest)
    return [
        str(part.content)
        for part in message.parts
        if isinstance(part, UserPromptPart) and _CATALOG in str(part.content)
    ]


async def test_the_request_after_a_report_carries_no_changed_catalog(tmp_path: Path):
    seen: list[tuple[list[ModelMessage], list[str]]] = []
    agent = _agent(lambda n: [_report("done")] if n == 1 else [TextPart("ok")], seen)

    _ = await agent.run("go", deps=_deps(await _caps(tmp_path)))

    (first, first_tools), (after, after_tools) = seen
    assert any(isinstance(p, ToolReturnPart) for p in after[-1].parts)
    assert _catalog_parts(first[-1]) == [] and _catalog_parts(after[-1]) == []
    assert after_tools == first_tools


async def test_a_woken_blocked_worker_reads_no_changed_catalog(tmp_path: Path):
    caps = await _caps(tmp_path)
    seen: list[tuple[list[ModelMessage], list[str]]] = []
    agent = _agent(lambda n: [_report("blocked")] if n == 1 else [TextPart("waiting")], seen)
    first = await agent.run("go", deps=_deps(caps))

    woken: list[tuple[list[ModelMessage], list[str]]] = []
    agent = _agent(lambda n: [_report("done")] if n == 1 else [TextPart("done")], woken)
    _ = await agent.run("host is 127.0.0.1", deps=_deps(caps), message_history=first.all_messages())

    messages, tools = woken[0]
    assert _catalog_parts(messages[-1]) == []
    assert tools == seen[0][1]


async def test_no_direct_call_runs_or_parks_after_a_report(tmp_path: Path):
    launcher = _Launcher()
    seen: list[tuple[list[ModelMessage], list[str]]] = []
    ran: list[str] = []

    def step(n: int) -> list[ToolCallPart | TextPart]:
        if n == 1:
            return [_report("done")]
        if n == 2:
            return [
                ToolCallPart("x_look", {"name": "a"}),
                ToolCallPart("x_launch", {"what": "b"}),
                ToolCallPart("ask_user_question", {"questions": [_QUESTION]}),
                ToolCallPart("load_capability", {"id": "release-notes"}),
                _report("done"),
            ]
        return [TextPart("ok")]

    deps = _deps(await _caps(tmp_path, launcher))
    deps.permission = "auto"
    result = await _agent(step, seen, ran).run("go", deps=deps)

    assert result.output == "ok", "nothing parked the run for approval or an answer"
    assert ran == []
    returned = _returns(seen, 3)
    assert len(returned) == 5
    assert all("a report ends the turn" in text for text in returned)
    assert len(launcher.filed) == 1, "the second report is refused, not filed over the first"


async def test_without_a_report_the_exit_parks_for_approval(tmp_path: Path):
    seen: list[tuple[list[ModelMessage], list[str]]] = []
    deps = _deps(await _caps(tmp_path))
    deps.permission = "auto"

    def step(_n: int) -> list[ToolCallPart | TextPart]:
        return [ToolCallPart("x_launch", {"what": "b"})]

    result = await _agent(step, seen).run("go", deps=deps)

    assert isinstance(result.output, DeferredToolRequests) and result.output.approvals


async def test_a_scripts_call_after_its_own_report_does_not_run(tmp_path: Path):
    launcher = _Launcher()
    seen: list[tuple[list[ModelMessage], list[str]]] = []
    ran: list[str] = []
    code = 'await subagent_report(status="done", report="r")\nawait x_look(name="a")\n"ok"'

    def step(n: int) -> list[ToolCallPart | TextPart]:
        if n == 1:
            return [ToolCallPart(RUN_CODE, {"code": code})]
        return [TextPart("ok")]

    _ = await _agent(step, seen, ran).run("go", deps=_deps(await _caps(tmp_path, launcher)))

    assert len(launcher.filed) == 1
    assert ran == []
    (returned,) = _returns(seen, 2)
    assert "a report ends the turn" in returned
