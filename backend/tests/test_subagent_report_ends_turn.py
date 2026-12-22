"""A spawned agent's filed report ends its turn: no model request follows it."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from pydantic_ai import ApprovalRequired, FunctionToolset, RunContext
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

from agent import build_chat_orchestrator
from core.config import Settings
from core.container import ServiceContainer
from runs import RunRegistry, RunStatus
from services.conversations import ConversationStore
from services.conversations.records import ConversationBinding
from services.subagents import FiledReport, SubagentLauncher
from tools import RunDeps
from tools.report import report_toolset

from ._agent_helpers import make_stores

type Reply = str | dict[int, DeltaToolCall]
type Script = Callable[[int], list[Reply]]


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


def _probe(ran: list[str]) -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain(metadata={"reach": "read"})
    def look(name: str) -> str:
        ran.append(name)
        return f"saw {name}"

    @toolset.tool(metadata={"reach": "read"})
    def gate(ctx: RunContext[RunDeps], name: str) -> str:
        if not ctx.tool_call_approved:
            raise ApprovalRequired()
        ran.append(f"gate {name}")
        return "opened"

    return toolset


def _call(index: int, name: str, args: dict[str, str]) -> dict[int, DeltaToolCall]:
    return {index: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=f"c{index}")}


def _report(status: str, index: int = 0) -> dict[int, DeltaToolCall]:
    return _call(index, "subagent_report", {"status": status, "report": f"{status} report"})


async def _turn(
    script: Script,
    *,
    prompt: str,
    store: ConversationStore,
    conversation_id: str,
    launcher: _Launcher,
    ran: list[str],
    spawned: bool = True,
    kind: str = "wake",
) -> tuple[RunStatus, list[list[ModelMessage]]]:
    requests: list[list[ModelMessage]] = []

    async def stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        requests.append(list(messages))
        for reply in script(len(requests)):
            yield reply

    caps = ServiceContainer()
    caps.add(launcher, as_type=SubagentLauncher)
    orchestrator = build_chat_orchestrator(
        prompt,
        model=FunctionModel(stream_function=stream_fn),
        categories={"subagent": report_toolset(), "x": _probe(ran)},
        capabilities=caps,
        store=store,
        conversation_id=conversation_id,
        binding=ConversationBinding(spawned=spawned),
    )
    run = RunRegistry().submit(
        kind=kind, owner_id="operator", orchestrator=orchestrator, conversation_id=conversation_id
    )
    await run.wait()
    return run.status, requests


@pytest.fixture
def _quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agent.engine.get_settings", lambda: Settings(verify_enabled=False))


@pytest.mark.usefixtures("_quiet")
class TestTheReportEndsTheTurn:
    async def test_no_request_follows_the_report(self, tmp_path: Path):
        _, store = await make_stores(tmp_path)
        await store.start()
        conv = await store.create_conversation("operator", title="t")
        launcher = _Launcher()
        ran: list[str] = []

        status, requests = await _turn(
            lambda _n: [_report("done")],
            prompt="go",
            store=store,
            conversation_id=conv,
            launcher=launcher,
            ran=ran,
        )

        assert status is RunStatus.done
        assert len(requests) == 1
        assert [r.status for r in launcher.filed] == ["done"]
        history = await store.history(conv)
        last = history[-1]
        assert isinstance(last, ModelRequest)
        assert [p.tool_name for p in last.parts if isinstance(p, ToolReturnPart)] == [
            "subagent_report"
        ]
        views = await store.messages_view(conv)
        assert views[0].role == "user" and views[-1].role == "assistant"

    @pytest.mark.parametrize(
        "sibling",
        [
            ("x_look", {"name": "a"}),
            ("x_gate", {"name": "a"}),
            ("run_code", {"code": 'await x_look(name="a")'}),
        ],
    )
    async def test_calls_beside_the_report_return_without_running(
        self, tmp_path: Path, sibling: tuple[str, dict[str, str]]
    ):
        _, store = await make_stores(tmp_path)
        await store.start()
        conv = await store.create_conversation("operator", title="t")
        ran: list[str] = []
        name, args = sibling

        status, requests = await _turn(
            lambda _n: [_call(0, name, args), _report("done", 1)],
            prompt="go",
            store=store,
            conversation_id=conv,
            launcher=_Launcher(),
            ran=ran,
        )

        assert status is RunStatus.done
        assert len(requests) == 1
        assert ran == []
        last = (await store.history(conv))[-1]
        assert isinstance(last, ModelRequest)
        returned = {
            p.tool_name: str(p.content) for p in last.parts if isinstance(p, ToolReturnPart)
        }
        assert set(returned) == {name, "subagent_report"}
        assert "it did not run: a report ends the turn" in returned[name]

    async def test_a_deferral_beside_the_report_is_refused_not_parked(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        # Without the sibling rule the gate's body runs and defers; the park branch holds.
        def never(_ctx: RunContext[RunDeps]) -> bool:
            return False

        monkeypatch.setattr("agent.code_mode.beside_a_report", never)
        _, store = await make_stores(tmp_path)
        await store.start()
        conv = await store.create_conversation("operator", title="t")
        launcher = _Launcher()
        ran: list[str] = []

        status, requests = await _turn(
            lambda _n: [_report("done"), _call(1, "x_gate", {"name": "a"})],
            prompt="go",
            store=store,
            conversation_id=conv,
            launcher=launcher,
            ran=ran,
        )

        assert status is RunStatus.done
        assert len(requests) == 1
        assert ran == []
        assert [r.text for r in launcher.filed] == ["done report"]
        last = (await store.history(conv))[-1]
        assert isinstance(last, ModelRequest)
        returned = {
            p.tool_name: str(p.content) for p in last.parts if isinstance(p, ToolReturnPart)
        }
        assert "a report ends the turn" in returned["x_gate"]

    async def test_an_operator_in_the_thread_still_gets_the_answer(self, tmp_path: Path):
        _, store = await make_stores(tmp_path)
        await store.start()
        conv = await store.create_conversation("operator", title="t")

        status, requests = await _turn(
            lambda n: [_report("done")] if n == 1 else ["here is what I found"],
            prompt="what did you find?",
            store=store,
            conversation_id=conv,
            launcher=_Launcher(),
            ran=[],
            kind="chat",
        )

        assert status is RunStatus.done
        assert len(requests) == 2
        assert (await store.latest_answer(conv)) == "here is what I found"

    async def test_a_woken_blocked_worker_works_and_reports_again(self, tmp_path: Path):
        _, store = await make_stores(tmp_path)
        await store.start()
        conv = await store.create_conversation("operator", title="t")
        launcher = _Launcher()
        ran: list[str] = []
        _ = await _turn(
            lambda _n: [_report("blocked")],
            prompt="go",
            store=store,
            conversation_id=conv,
            launcher=launcher,
            ran=ran,
        )

        def woken(n: int) -> list[Reply]:
            return [_call(0, "x_look", {"name": "b"})] if n == 1 else [_report("done")]

        status, requests = await _turn(
            woken,
            prompt="the host is 127.0.0.1",
            store=store,
            conversation_id=conv,
            launcher=launcher,
            ran=ran,
        )

        assert status is RunStatus.done
        assert len(requests) == 2
        assert ran == ["b"]
        assert [r.status for r in launcher.filed] == ["blocked", "done"]
        # The wake's prompt follows the stored tool return as its own request.
        opening = requests[0]
        assert isinstance(opening[-1], ModelRequest)
        assert any(isinstance(m, ModelResponse) for m in opening)
        assert "the host is 127.0.0.1" in str(opening[-1].parts)

    async def test_a_thread_that_does_not_report_answers_as_before(self, tmp_path: Path):
        _, store = await make_stores(tmp_path)
        await store.start()
        conv = await store.create_conversation("operator", title="t")

        def script(n: int) -> list[Reply]:
            return [_call(0, "x_look", {"name": "a"})] if n == 1 else ["done"]

        status, requests = await _turn(
            script,
            prompt="go",
            store=store,
            conversation_id=conv,
            launcher=_Launcher(),
            ran=[],
            spawned=False,
        )

        assert status is RunStatus.done
        assert len(requests) == 2
        assert (await store.latest_answer(conv)) == "done"
