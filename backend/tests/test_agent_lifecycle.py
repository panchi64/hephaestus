"""What an agent's parent hears, and when: a report stands until its own agent replaces it,
an agent can wait for the ones below it, and a restart is told like any other ending."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import httpx2
import pytest
from fastapi import FastAPI
from pydantic_ai import ModelMessage, ModelRequest, ModelResponse, TextPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

from core.parts import COMMAND_FINISHED_TOPIC
from harness.manifest import HarnessContext
from harness.manifests._inbox_dispatch import InboxDispatcher
from harness.manifests._subagent_wake import SubagentWake
from harness.run_terminal import RunTerminalDispatcher
from harness.turns import UnattendedTurns
from models.subagent import SubagentRecord
from routes.chat.schemas import ChatCreated
from routes.deps import app_state
from runs import Run
from runs.stop import StopCause
from services.agents import AgentDefinition, builtin_roster
from services.registry import ModelRegistry
from services.subagents import ROOT_HANDLE, LaunchedSubagent, SubagentParent, SubtreeStopper
from tests._helpers import client_app, register_stub_provider, sent_texts, stub_resolution
from tests._json import arr, json_body
from tests.test_subagents_launch import launcher_of, records_of, settle_run

OWNER = "operator"
EXPLORER = builtin_roster()["explorer"]

#: What parks a finished agent's worktree, where the wake looks it up.
PARK = "harness.manifests._subagent_wake.park_worktree"

#: What a scripted thread does next, from its first message and what its latest request says.
type Script = Callable[[str, str], str | dict[str, object]]


def _report(status: str, text: str) -> dict[str, object]:
    return {"status": status, "report": text}


class _Model:
    """Runs every thread off one script: a string is an answer, a dict files a report."""

    def __init__(self, script: Script) -> None:
        self.script: Script = script
        #: Each request as (the thread's first message, the text the request added).
        self.seen: list[tuple[str, str]] = []
        self.gate: asyncio.Event = asyncio.Event()
        #: Which requests besides a ``GATED`` thread's wait for the gate.
        self.holds: Callable[[str, str], bool] = lambda _first, _latest: False

    def heard_by(self, task: str) -> list[str]:
        return [latest for first, latest in self.seen if first == task]

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        async def stream(
            messages: list[ModelMessage], _info: AgentInfo
        ) -> AsyncIterator[str | DeltaToolCalls]:
            requests = [m for m in messages if isinstance(m, ModelRequest)]
            first = next((t for m in requests for t in sent_texts(m)), "")
            returned = [str(p.content) for p in requests[-1].parts if isinstance(p, ToolReturnPart)]
            latest = "\n".join([*returned, *sent_texts(requests[-1])])
            self.seen.append((first, latest))
            step = self.script(first, latest)
            if first == GATED or self.holds(first, latest):
                _ = await self.gate.wait()
            if isinstance(step, str):
                yield step
            else:
                yield {0: DeltaToolCall(name="subagent_report", json_args=json.dumps(step))}

        def titled(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
            return ModelResponse(parts=[TextPart("ok")])

        register_stub_provider(monkeypatch)

        async def resolve_detailed(self: ModelRegistry, _role: str, **_kwargs: object):
            return await stub_resolution(self, FunctionModel(titled, stream_function=stream))

        monkeypatch.setattr(ModelRegistry, "resolve_detailed", resolve_detailed)


GATED = "read the parser once the gate opens"
LEAD = "split the review between agents"
WRITER = "write the config file"


async def _root(app: FastAPI) -> str:
    return await app_state(app).conversations.create_conversation(OWNER, title="root")


async def _lead(app: FastAPI) -> AgentDefinition:
    values: dict[str, object] = {
        "name": "lead",
        "description": "Splits work up.",
        "instructions": "Delegate.",
        "can_delegate": True,
        "permission_ceiling": "plan",
    }
    return await app_state(app).agent_store.create(OWNER, values, published=True)


async def _spawn(
    app: FastAPI, agent: AgentDefinition, task: str, handle: str, parent: str
) -> LaunchedSubagent:
    return await launcher_of(app).launch(
        OWNER, agent, task, handle=handle, parent=SubagentParent(conversation_id=parent)
    )


async def _quiet(app: FastAPI) -> None:
    """Every run has ended and everything its end started has too."""
    runs = app_state(app).runs
    for _ in range(300):
        before = runs.list()
        if all(run.is_terminal or run.is_parked for run in before):
            for run in before:
                await settle_run(app, run.id)
            if len(runs.list()) == len(before):
                return
        await asyncio.sleep(0.02)
    raise AssertionError(f"runs never settled: {[(r.kind, r.status) for r in runs.list()]}")


async def _settled(app: FastAPI, started: LaunchedSubagent) -> None:
    """Every turn this agent has taken so far has ended and been dealt with."""
    for run in app_state(app).runs.list():
        if run.conversation_id == started.conversation_id:
            await settle_run(app, run.id)


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


async def _row(app: FastAPI, started: LaunchedSubagent) -> SubagentRecord:
    row = await records_of(app).by_child(started.conversation_id)
    assert row is not None
    return row


def _reports_to_root(model: _Model) -> list[str]:
    tasks = {GATED, LEAD, WRITER}
    return [latest for first, latest in model.seen if first not in tasks]


async def test_a_siblings_message_leaves_a_finished_agents_report_standing(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first != WRITER:
            return "ok"
        return _report("done", "wrote it") if latest == WRITER else "Noted."

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        sibling = await _spawn(app, EXPLORER, GATED, "reader", root)
        await _until(lambda: bool(_reports_to_root(model)))

        _ = await launcher_of(app).message(OWNER, sibling.conversation_id, "writer", "FYI: read")
        await _until(lambda: len(model.heard_by(WRITER)) == 2)
        await _settled(app, writer)

        view = await launcher_of(app).read(OWNER, root, "writer")
        assert (view.status, view.summary) == ("done", "wrote it")
        assert len(_reports_to_root(model)) == 1
        model.gate.set()
        await _quiet(app)


async def test_a_parents_message_still_owes_a_report_and_keeps_the_earlier_one(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first != WRITER:
            return "ok"
        return _report("done", "fixed the port" if "wrong port" in latest else "wrote it")

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        _ = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _quiet(app)

        _ = await launcher_of(app).message(OWNER, root, "writer", "wrong port, fix it")
        await _quiet(app)

        view = await launcher_of(app).read(OWNER, root, "writer")
        assert view.summary == "fixed the port"
        assert view.earlier_reports == ("wrote it",)
        assert len(_reports_to_root(model)) == 2


async def test_the_operator_chatting_with_a_blocked_agent_leaves_it_blocked(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first == WRITER and "how is it going" in latest:
            return "Waiting on the port."
        return _report("blocked", "Which port?") if first == WRITER else "ok"

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (client, app):
        root = await _root(app)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _quiet(app)

        await _say(client, writer, "how is it going")
        await _quiet(app)

        view = await launcher_of(app).read(OWNER, root, "writer")
        assert (view.status, view.summary) == ("blocked", "Which port?")
        assert len(_reports_to_root(model)) == 1


async def test_an_agent_waits_for_its_own_and_files_once(monkeypatch: pytest.MonkeyPatch):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first == GATED:
            return _report("done", "the parser is fine")
        if first != LEAD:
            return "ok"
        return _report("done", "all reviewed") if "parser is fine" in latest else "Waiting."

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        _ = await _spawn(app, EXPLORER, GATED, "reader", lead.conversation_id)
        await settle_run(app, lead.run_id)

        assert (await _row(app, lead)).status == "running"
        assert not _reports_to_root(model)
        assert await launcher_of(app).awaiting_reports(OWNER, root)

        model.gate.set()
        await _quiet(app)
        assert not any("without calling" in heard for heard in model.heard_by(LEAD))
        (heard,) = _reports_to_root(model)
        assert "all reviewed" in heard
        assert (await _row(app, lead)).status == "done"


async def test_an_agent_cannot_be_done_while_its_own_still_work(monkeypatch: pytest.MonkeyPatch):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first == GATED:
            return _report("done", "the parser is fine")
        if first != LEAD or "still working" in latest.lower() and "reader" in latest:
            return "Waiting."
        return _report("done", "all reviewed")

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        _ = await _spawn(app, EXPLORER, GATED, "reader", lead.conversation_id)
        await settle_run(app, lead.run_id)

        assert (await _row(app, lead)).status == "running"
        model.gate.set()
        await _quiet(app)
        assert len(_reports_to_root(model)) == 1


async def test_a_report_names_the_agents_still_working(monkeypatch: pytest.MonkeyPatch):
    model = _Model(lambda first, _: _report("done", "ok") if first in {GATED, WRITER} else "ok")
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        _ = await _spawn(app, EXPLORER, GATED, "reader", root)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await settle_run(app, writer.run_id)
        await _until(lambda: bool(_reports_to_root(model)))
        assert "Still working when this was filed: `reader`." in _reports_to_root(model)[0]

        model.gate.set()
        await _quiet(app)
        assert "None of your other agents is working." in _reports_to_root(model)[-1]


async def test_a_turn_that_ends_before_its_opener_returns_is_still_settled(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda first, _: _report("done", "wrote it") if first == WRITER else "ok")
    model.install(monkeypatch)

    def settling[**P](
        submit: Callable[P, Awaitable[ChatCreated]], app: FastAPI, root: str
    ) -> Callable[P, Awaitable[ChatCreated]]:
        async def submitted(*args: P.args, **kwargs: P.kwargs) -> ChatCreated:
            created = await submit(*args, **kwargs)
            records = records_of(app)
            # Not `settle_run`: the hooks it waits for include one that needs this wake's lock.
            async with asyncio.timeout(5):
                while created.conversation_id != root:
                    row = await records.by_run(created.run_id)
                    if row is not None and row.status == "done":
                        break
                    await asyncio.sleep(0.01)
            return created

        return submitted

    async with client_app() as (_client, app):
        root = await _root(app)
        slow = settling(UnattendedTurns.submit, app, root)
        monkeypatch.setattr(UnattendedTurns, "submit", slow)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        assert (await _row(app, writer)).status == "done"

        _ = await launcher_of(app).message(OWNER, root, "writer", "once more")
        assert (await _row(app, writer)).status == "done"
        await _quiet(app)


async def _strand(app: FastAPI, *rows: LaunchedSubagent) -> None:
    """End these agents' runs as a dying process does: gone, with nothing settled."""
    for started in rows:
        run = app_state(app).runs.get(started.run_id)
        assert isinstance(run, Run)
        _ = await app_state(app).runs.cancel(run.id, cause=StopCause.shutdown)
        await settle_run(app, run.id)
        assert (await _row(app, started)).status == "running"


def _wake(app: FastAPI) -> SubagentWake:
    wake = cast(object, app.state.subagent_wake)
    assert isinstance(wake, SubagentWake)
    return wake


def _dispatcher(app: FastAPI) -> InboxDispatcher:
    dispatcher = cast(object, app.state.inbox_dispatcher)
    assert isinstance(dispatcher, InboxDispatcher)
    return dispatcher


async def _say(client: httpx2.AsyncClient, to: LaunchedSubagent, prompt: str) -> None:
    """The operator writes in an agent's own thread."""
    sent = await client.post(
        "/chat", json={"conversation_id": to.conversation_id, "prompt": prompt}
    )
    assert sent.status_code == 202


def _later() -> datetime:
    return datetime.now(UTC) + timedelta(seconds=1)


async def test_a_restart_is_reported_and_the_agent_can_be_continued(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        return _report("done", "read it") if first == GATED and "carry on" in latest else "ok"

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        reader = await _spawn(app, EXPLORER, GATED, "reader", root)
        await _until(lambda: bool(model.heard_by(GATED)))
        await _strand(app, reader)
        assert not _reports_to_root(model)

        await _wake(app).restarted(before=_later())
        await _until(lambda: bool(_reports_to_root(model)))
        assert "stopped by a restart" in _reports_to_root(model)[0]
        assert "`agents_message` to `reader`" in _reports_to_root(model)[0]
        assert (await _row(app, reader)).status == "stopped"

        model.gate.set()
        _ = await launcher_of(app).message(OWNER, root, "reader", "carry on")
        await _quiet(app)
        assert (await _row(app, reader)).status == "done"


async def test_after_a_restart_a_waiting_agent_hears_from_the_one_below_it(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first != LEAD:
            return "ok"
        return _report("failed", "lost it") if "restart" in latest else "Waiting."

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        reader = await _spawn(app, EXPLORER, GATED, "reader", lead.conversation_id)
        await settle_run(app, lead.run_id)
        await _strand(app, reader)

        await _wake(app).restarted(before=_later())
        await _quiet(app)
        (heard,) = _reports_to_root(model)
        assert "lost it" in heard


async def test_a_message_waiting_as_an_agent_files_leaves_its_report_standing(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first != WRITER:
            return "ok"
        return _report("done", "wrote it") if latest == WRITER else "Noted."

    model = _Model(script)
    model.install(monkeypatch)
    late = ["FYI: read"]
    ended = RunTerminalDispatcher.__call__
    async with client_app() as (_client, app):
        runs = app_state(app).runs
        root = await _root(app)

        def with_a_message_waiting(self: RunTerminalDispatcher, run: Run) -> None:
            if run.conversation_id and late:
                inbox = runs.inbox(run.conversation_id, OWNER)
                _ = inbox.enqueue(late.pop(), source="agent", sender="reader")
            ended(self, run)

        monkeypatch.setattr(RunTerminalDispatcher, "__call__", with_a_message_waiting)
        _ = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _quiet(app)

        assert any("FYI: read" in heard for heard in model.heard_by(WRITER))
        view = await launcher_of(app).read(OWNER, root, "writer")
        assert (view.status, view.summary) == ("done", "wrote it")
        (heard,) = _reports_to_root(model)
        assert "wrote it" in heard


async def test_of_agents_finishing_together_the_last_names_nobody_as_working(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda first, _: _report("done", "ok") if first in {GATED, WRITER} else "ok")
    model.install(monkeypatch)
    together = asyncio.Barrier(2)

    async def at_once(_ctx: HarnessContext, _row: SubagentRecord) -> None:
        async with asyncio.timeout(5):
            _ = await together.wait()

    monkeypatch.setattr(PARK, at_once)
    async with client_app() as (_client, app):
        root = await _root(app)
        _ = await _spawn(app, EXPLORER, GATED, "reader", root)
        _ = await _spawn(app, EXPLORER, WRITER, "writer", root)
        model.gate.set()
        await _quiet(app)

        heard = "\n".join(_reports_to_root(model))
        assert heard.count("Still working when this was filed") == 1
        assert heard.count("None of your other agents is working.") == 1


async def test_stopping_what_an_agent_waits_on_sets_it_going_again(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first != LEAD:
            return "ok"
        return _report("done", "did it myself") if "stopped" in latest else "Waiting."

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        reader = await _spawn(app, EXPLORER, GATED, "reader", lead.conversation_id)
        await _settled(app, lead)
        # Waiting with no run of its own, so no run ends to tell the one above it.
        await _strand(app, reader)

        assert (await launcher_of(app).stop(OWNER, root, "reader")).handles == ["reader"]
        await _quiet(app)
        (heard,) = _reports_to_root(model)
        assert "did it myself" in heard


async def test_an_agent_still_owing_a_report_is_told_so_after_the_operators_turn(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first != GATED:
            return "ok"
        return _report("done", "read it") if "still waiting on your task" in latest else "Hello."

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (client, app):
        root = await _root(app)
        reader = await _spawn(app, EXPLORER, GATED, "reader", root)
        await _until(lambda: bool(model.heard_by(GATED)))
        await _strand(app, reader)
        model.gate.set()

        await _say(client, reader, "hello there")
        await _quiet(app)
        assert (await _row(app, reader)).status == "done"
        (heard,) = _reports_to_root(model)
        assert "read it" in heard


async def test_a_restart_leaves_an_agent_to_the_report_already_in_its_inbox(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first != LEAD:
            return "ok"
        return _report("done", "all reviewed") if "parser is fine" in latest else "Waiting."

    model = _Model(script)
    model.holds = lambda first, latest: first == LEAD and latest == LEAD
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        await _until(lambda: bool(model.heard_by(LEAD)))
        await _strand(app, lead)
        dispatcher = _dispatcher(app)
        _ = (
            app_state(app)
            .runs.inbox(lead.conversation_id, OWNER)
            .enqueue("the parser is fine", source="subagent", sender="reader")
        )

        await _wake(app).restarted(before=_later())
        assert (await _row(app, lead)).status == "running"
        await dispatcher.dispatch(OWNER, lead.conversation_id)
        await _quiet(app)
        (heard,) = _reports_to_root(model)
        assert "all reviewed" in heard


async def test_a_shutdown_lets_a_report_on_its_way_arrive():
    delivered: list[str] = []

    async def deliver() -> None:
        await asyncio.sleep(0.05)
        delivered.append("wrote it")

    dispatcher = RunTerminalDispatcher()
    dispatcher.tasks.adopt(asyncio.create_task(deliver()))
    await dispatcher.drain()
    assert delivered == ["wrote it"]


async def test_a_wake_cut_by_a_shutdown_leaves_word_for_the_next_process(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda first, _: _report("done", "wrote it") if first == WRITER else "ok")
    model.holds = lambda first, latest: first != WRITER and "platform restarted" not in latest
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        _ = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _until(lambda: bool(_reports_to_root(model)))
        run = app_state(app).runs.active_run_for(root, OWNER)
        assert run is not None
        _ = await app_state(app).runs.cancel(run.id, cause=StopCause.shutdown)
        await _quiet(app)

        assert "The platform restarted" in _reports_to_root(model)[-1]


async def test_a_parents_message_landing_as_another_wakes_the_agent_is_answered(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first != WRITER:
            return "ok"
        if latest == WRITER:
            return _report("done", "wrote it")
        return _report("done", "fixed the port") if "without calling" in latest else "Noted."

    model = _Model(script)
    model.install(monkeypatch)
    submit = UnattendedTurns.submit
    async with client_app() as (_client, app):
        root = await _root(app)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        sibling = await _spawn(app, EXPLORER, GATED, "reader", root)
        await _until(lambda: bool(_reports_to_root(model)))
        await _settled(app, writer)
        inbox = app_state(app).runs.inbox(writer.conversation_id, OWNER)
        instruction = ["wrong port, fix it"]

        def landing[**P](
            real: Callable[P, Awaitable[ChatCreated]],
        ) -> Callable[P, Awaitable[ChatCreated]]:
            async def submitted(*args: P.args, **kwargs: P.kwargs) -> ChatCreated:
                if instruction:
                    _ = inbox.enqueue(instruction.pop(), source="agent", sender=ROOT_HANDLE)
                return await real(*args, **kwargs)

            return submitted

        monkeypatch.setattr(UnattendedTurns, "submit", landing(submit))
        _ = await launcher_of(app).message(OWNER, sibling.conversation_id, "writer", "FYI: read")
        await _until(lambda: len(_reports_to_root(model)) == 2)
        await _settled(app, writer)

        assert (await launcher_of(app).read(OWNER, root, "writer")).summary == "fixed the port"
        model.gate.set()
        await _quiet(app)


async def test_a_stopped_agent_the_operator_takes_up_again_hears_from_its_own(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first == GATED:
            return _report("done", "the parser is fine")
        if first != LEAD:
            return "ok"
        return _report("done", "all reviewed") if "parser is fine" in latest else "Waiting."

    model = _Model(script)
    model.holds = lambda first, latest: first == LEAD and latest == LEAD
    model.install(monkeypatch)
    async with client_app() as (client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        await _until(lambda: bool(model.heard_by(LEAD)))
        _ = await launcher_of(app).stop(OWNER, root, "lead")
        await _settled(app, lead)
        assert (await _row(app, lead)).status == "cancelled"

        _ = await _spawn(app, EXPLORER, GATED, "reader", lead.conversation_id)
        await _say(client, lead, "carry on after all")
        await _until(lambda: len(model.heard_by(LEAD)) == 2)
        await _settled(app, lead)
        assert (await _row(app, lead)).status == "running"

        model.gate.set()
        await _quiet(app)
        assert "all reviewed" in _reports_to_root(model)[-1]
        assert (await _row(app, lead)).status == "done"


@pytest.mark.parametrize("by_operator", [False, True])
async def test_an_agent_cannot_wait_on_one_that_only_reads_a_note(
    monkeypatch: pytest.MonkeyPatch, by_operator: bool
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first == WRITER:
            return _report("done", "wrote it") if latest == WRITER else "Noted."
        if first != LEAD:
            return "ok"
        if "without calling" in latest:
            return _report("done", "all reviewed")
        return "Waiting."

    model = _Model(script)
    model.holds = lambda first, latest: first == WRITER and "FYI" in latest
    model.install(monkeypatch)
    async with client_app() as (client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        await _until(lambda: len(_reports_to_root(model)) == 1)
        await _quiet(app)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", lead.conversation_id)
        await _quiet(app)
        sibling = await _spawn(app, EXPLORER, GATED, "reader", root)
        if by_operator:
            await _say(client, writer, "FYI: read")
        else:
            _ = await launcher_of(app).message(
                OWNER, sibling.conversation_id, "writer", "FYI: read"
            )
        await _until(lambda: len(model.heard_by(WRITER)) == 2)
        told = len(_reports_to_root(model))

        assert not await launcher_of(app).awaiting_reports(OWNER, lead.conversation_id)
        _ = await launcher_of(app).message(OWNER, root, "lead", "finish and report back")
        await _until(lambda: len(_reports_to_root(model)) > told)
        assert "all reviewed" in _reports_to_root(model)[told]
        assert (await _row(app, lead)).status == "done"
        model.gate.set()
        await _quiet(app)


async def test_an_agent_left_waiting_on_nobody_is_set_going(monkeypatch: pytest.MonkeyPatch):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first == WRITER:
            return _report("done", "wrote it") if latest == WRITER else "Noted."
        if first != LEAD:
            return "ok"
        return _report("done", "all reviewed") if "None of your agents" in latest else "Waiting."

    model = _Model(script)
    model.holds = lambda first, latest: first == LEAD and "wrote it" in latest
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        await _quiet(app)
        _ = await _spawn(app, EXPLORER, WRITER, "writer", lead.conversation_id)
        await _until(lambda: any("wrote it" in heard for heard in model.heard_by(LEAD)))
        # Left open with no turn, as when it ended believing the writer still worked.
        run = app_state(app).runs.active_run_for(lead.conversation_id, OWNER)
        assert run is not None
        await records_of(app).reopen((await _row(app, lead)).id, run.id)
        _ = _dispatcher(app).standing.pop(run.id, None)
        _ = await app_state(app).runs.cancel(run.id, cause=StopCause.shutdown)
        await settle_run(app, run.id)
        assert (await _row(app, lead)).status == "running"

        model.gate.set()
        _ = await launcher_of(app).message(OWNER, root, "writer", "one more thing")
        await _quiet(app)
        assert "all reviewed" in "\n".join(_reports_to_root(model))
        assert (await _row(app, lead)).status == "done"


async def test_a_report_filed_before_a_slow_shutdown_arrives_after_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    model = _Model(lambda first, _: _report("done", "the findings") if first == WRITER else "ok")
    model.install(monkeypatch)
    parking = asyncio.Event()

    async def stuck(_ctx: HarnessContext, _row: SubagentRecord) -> None:
        parking.set()
        _ = await asyncio.Event().wait()

    with monkeypatch.context() as slow:
        slow.setattr(PARK, stuck)
        async with client_app(home=tmp_path) as (_client, app):
            root = await _root(app)
            writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
            async with asyncio.timeout(5):
                _ = await parking.wait()
    assert not _reports_to_root(model)

    async with client_app(home=tmp_path) as (_client, app):
        await _until(lambda: bool(_reports_to_root(model)))
        await _quiet(app)
        (heard,) = _reports_to_root(model)
        assert "the findings" in heard
        assert "restart" not in heard
        view = await launcher_of(app).read(OWNER, root, "writer")
        assert (view.status, view.summary, view.earlier_reports) == ("done", "the findings", ())
        assert (await _row(app, writer)).filed_status is None


async def test_a_report_arrives_though_its_worktree_could_not_be_parked(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda first, _: _report("done", "wrote it") if first == WRITER else "ok")
    model.install(monkeypatch)

    async def broken(_ctx: HarnessContext, _row: SubagentRecord) -> None:
        raise OSError("no such disk")

    monkeypatch.setattr(PARK, broken)
    async with client_app() as (_client, app):
        root = await _root(app)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _quiet(app)

        (heard,) = _reports_to_root(model)
        assert "wrote it" in heard
        assert (await _row(app, writer)).status == "done"


async def test_stopping_a_finished_agent_leaves_its_report_standing(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda first, _: _report("done", "wrote it") if first == WRITER else "ok")
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _quiet(app)

        assert (await launcher_of(app).stop(OWNER, root, "writer")).handles == []
        assert (await _row(app, writer)).status == "done"
        _ = await launcher_of(app).message(OWNER, root, "writer", "once more")
        await _quiet(app)
        assert len(_reports_to_root(model)) == 2


@pytest.mark.parametrize("by_operator", [False, True])
async def test_an_agent_stopped_while_its_report_is_on_its_way_is_told_once_as_a_stop(
    monkeypatch: pytest.MonkeyPatch, by_operator: bool
):
    model = _Model(lambda first, _: _report("done", "wrote it") if first == WRITER else "ok")
    model.install(monkeypatch)
    parking, parked = asyncio.Event(), asyncio.Event()

    async def slow(_ctx: HarnessContext, _row: SubagentRecord) -> None:
        parking.set()
        _ = await parked.wait()

    monkeypatch.setattr(PARK, slow)
    async with client_app() as (_client, app):
        root = await _root(app)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        async with asyncio.timeout(5):
            _ = await parking.wait()

        if by_operator:
            stopper = app_state(app).capabilities.get(SubtreeStopper)
            stopped = await stopper.stop_agent(OWNER, writer.conversation_id)
        else:
            stopped = (await launcher_of(app).stop(OWNER, root, "writer")).handles
        parked.set()
        await _quiet(app)

        assert stopped == ["writer"]
        (heard,) = _reports_to_root(model)
        who = "the operator" if by_operator else "its parent"
        assert f"stopped by {who}, after filing a done report" in heard
        assert (await _row(app, writer)).status == "cancelled"


async def test_a_limit_stop_reported_before_a_restart_is_still_one_after_it(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda _first, _latest: "ok")
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        reader = await _spawn(app, EXPLORER, GATED, "reader", root)
        await _until(lambda: bool(model.heard_by(GATED)))
        await _strand(app, reader)
        await records_of(app).hold_report(
            (await _row(app, reader)).id,
            status="blocked",
            summary="half the files read",
            cause=StopCause.turn_limit,
        )

        await _wake(app).restarted(before=_later())
        await _quiet(app)

        (heard,) = _reports_to_root(model)
        assert "stopped at its turn limit, after filing a blocked report" in heard
        assert "half the files read" in heard
        row = await _row(app, reader)
        assert (row.status, row.filed_status, row.filed_cause) == ("stopped", None, None)


async def test_a_report_landing_as_the_operator_takes_an_agent_up_again_is_kept(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first == GATED:
            return _report("done", "the parser is fine")
        if first != LEAD:
            return "ok"
        return _report("done", "all reviewed") if "parser is fine" in latest else "Waiting."

    model = _Model(script)
    model.holds = lambda first, latest: first == LEAD and latest == LEAD
    model.install(monkeypatch)
    settled = SubagentWake.settled

    async def slowly(self: SubagentWake, run: Run, watched: bool) -> None:
        if run.kind == "chat":
            model.gate.set()
            await asyncio.sleep(0.05)
        await settled(self, run, watched)

    monkeypatch.setattr(SubagentWake, "settled", slowly)
    async with client_app() as (client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        await _until(lambda: bool(model.heard_by(LEAD)))
        _ = await launcher_of(app).stop(OWNER, root, "lead")
        await _settled(app, lead)
        _ = await _spawn(app, EXPLORER, GATED, "reader", lead.conversation_id)
        await _say(client, lead, "carry on after all")
        await _quiet(app)
        assert any("parser is fine" in heard for heard in model.heard_by(LEAD))


async def test_a_crash_while_reading_a_note_leaves_the_report_standing(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda first, _: _report("done", "wrote it") if first == WRITER else "ok")
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _quiet(app)
        # The row as a crash leaves it: open on a run that is gone.
        await records_of(app).reopen((await _row(app, writer)).id, "gone", standing="done")

        await _wake(app).restarted(before=_later())
        await _quiet(app)
        assert (await _row(app, writer)).status == "done"
        assert len(_reports_to_root(model)) == 1


async def test_one_agent_failing_at_startup_does_not_silence_the_others(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda _first, _latest: "ok")
    model.holds = lambda first, _latest: first == WRITER
    model.install(monkeypatch)

    async def broken(_ctx: HarnessContext, row: SubagentRecord) -> None:
        if row.handle == "reader":
            raise OSError("no such disk")

    async with client_app() as (_client, app):
        root = await _root(app)
        reader = await _spawn(app, EXPLORER, GATED, "reader", root)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _until(lambda: bool(model.heard_by(GATED) and model.heard_by(WRITER)))
        await _strand(app, reader, writer)
        monkeypatch.setattr(PARK, broken)

        await _wake(app).restarted(before=_later())
        await _quiet(app)
        assert (await _row(app, writer)).status == "stopped"
        assert "`writer`" in "\n".join(_reports_to_root(model))


async def test_a_restart_leaves_an_agent_to_the_message_already_in_its_inbox(
    monkeypatch: pytest.MonkeyPatch,
):
    def script(first: str, latest: str) -> str | dict[str, object]:
        return _report("done", "fixed the port") if first == GATED and "port" in latest else "ok"

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        reader = await _spawn(app, EXPLORER, GATED, "reader", root)
        await _until(lambda: bool(model.heard_by(GATED)))
        await _strand(app, reader)
        model.gate.set()
        inbox = app_state(app).runs.inbox(reader.conversation_id, OWNER)
        _ = inbox.enqueue("wrong port, fix it", source="agent", sender=ROOT_HANDLE)

        await _wake(app).restarted(before=_later())
        assert (await _row(app, reader)).status == "running"
        await _dispatcher(app).dispatch(OWNER, reader.conversation_id)
        await _quiet(app)
        (heard,) = _reports_to_root(model)
        assert "fixed the port" in heard


async def test_a_stopped_agent_is_not_set_going_by_what_waits_for_it(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda _first, _latest: "ok")
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        reader = await _spawn(app, EXPLORER, GATED, "reader", root)
        await _until(lambda: bool(model.heard_by(GATED)))
        inbox = app_state(app).runs.inbox(reader.conversation_id, OWNER)
        _ = inbox.enqueue("the notes moved", source="agent", sender="writer")
        model.gate.set()

        _ = await launcher_of(app).stop(OWNER, root, "reader")
        await _quiet(app)
        assert (await _row(app, reader)).status == "cancelled"
        assert len(model.heard_by(GATED)) == 1


async def test_a_command_ending_as_an_agent_files_is_not_another_turn(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda first, _: _report("done", "wrote it") if first == WRITER else "ok")
    model.install(monkeypatch)
    late = ["Background command `abc` finished."]
    ended = RunTerminalDispatcher.__call__
    async with client_app() as (_client, app):
        runs = app_state(app).runs
        root = await _root(app)

        def with_a_command_finished(self: RunTerminalDispatcher, run: Run) -> None:
            if run.conversation_id and late:
                _ = runs.inbox(run.conversation_id, OWNER).enqueue(
                    late.pop(), source="system", notice=COMMAND_FINISHED_TOPIC
                )
            ended(self, run)

        monkeypatch.setattr(RunTerminalDispatcher, "__call__", with_a_command_finished)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _quiet(app)

        assert len(model.heard_by(WRITER)) == 1
        assert runs.inbox(writer.conversation_id, OWNER).messages == ()


async def test_the_operator_can_stop_an_agent_that_waits_on_its_own(
    monkeypatch: pytest.MonkeyPatch,
):
    model = _Model(lambda first, _latest: "Waiting." if first == LEAD else "ok")
    model.install(monkeypatch)
    async with client_app() as (client, app):
        root = await _root(app)
        lead = await _spawn(app, await _lead(app), LEAD, "lead", root)
        reader = await _spawn(app, EXPLORER, GATED, "reader", lead.conversation_id)
        await _settled(app, lead)
        assert (await _row(app, lead)).status == "running"

        path = f"/conversations/{lead.conversation_id}/agent/stop"
        sent = await client.post(path)
        assert sent.status_code == 200
        assert set(arr(json_body(sent)["stopped"])) == {"lead", "reader"}
        await _quiet(app)
        assert {(await _row(app, each)).status for each in (lead, reader)} == {"cancelled"}
        (heard,) = _reports_to_root(model)
        assert "`lead`" in heard and "stopped by the operator" in heard
        assert (await client.post(path)).status_code == 409


async def test_a_restart_leaves_a_blocked_agent_answerable(monkeypatch: pytest.MonkeyPatch):
    def script(first: str, latest: str) -> str | dict[str, object]:
        if first != WRITER:
            return "ok"
        return _report("done", "done") if "8743" in latest else _report("blocked", "Which port?")

    model = _Model(script)
    model.install(monkeypatch)
    async with client_app() as (_client, app):
        root = await _root(app)
        writer = await _spawn(app, EXPLORER, WRITER, "writer", root)
        await _quiet(app)

        await _wake(app).restarted(before=_later())
        assert (await _row(app, writer)).status == "blocked"
        _ = await launcher_of(app).message(OWNER, root, "writer", "8743")
        await _quiet(app)
        assert (await _row(app, writer)).status == "done"
