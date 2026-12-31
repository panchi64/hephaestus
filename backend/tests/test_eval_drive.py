"""Driving the dev instance: steering a busy turn, mid-run actions, waiting out deliveries
and recording sub-agents' own runs — against a fake transport."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx2
import pytest
from pydantic import JsonValue

from core.serde import parse_json
from devkit.instance import DevInstance
from evals.drive.client import (
    DevClient,
    Policy,
    Queued,
    Started,
    eval_may_approve,
    policy_refusal,
)
from evals.drive.instance import HOSTED, Instance, session
from evals.drive.timeline import SubagentRecord
from evals.suite.actions import Actor
from evals.suite.evidence import Evidence, PutBack, Skipped
from evals.suite.record import Sample
from evals.suite.sample import Watcher, clear_threads, listed_threads, score_and_clear
from evals.suite.setup import Ledger, index_folder, memory_folder, post_events, stray_index
from evals.suite.spec import Action, Event
from runs.events.approvals import ApprovalRequired
from runs.events.lifecycle import AnswerDelta, RunEnded
from runs.events.tools import ToolCompleted, ToolStarted
from runs.events.union import EventBody
from services.memory_files import INDEX
from tests._eval_helpers import scenario
from tests._json import obj


def _sse(*bodies: EventBody) -> str:
    return "".join(
        f"data: {json.dumps({**body.model_dump(mode='json'), 'seq': seq})}\n\n"
        for seq, body in enumerate(bodies, start=1)
    )


def _run(run_id: str, conversation_id: str, kind: str = "linked") -> dict[str, object]:
    return {
        "id": run_id,
        "kind": kind,
        "status": "done",
        "created_at": "2026-11-01T12:00:00Z",
        "conversationId": conversation_id,
    }


async def test_a_prompt_that_opens_with_a_slash_carries_its_command() -> None:
    sent: list[JsonValue] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        sent.append(parse_json(request.content))
        return httpx2.Response(202, json={"run_id": "r1", "conversation_id": "c1"})

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    _ = await client.post("/agent:explorer find it", None)
    _ = await client.post("either/or?", None)
    await client.aclose()

    command, plain = (obj(body) for body in sent)
    assert command["prompt"] == "/agent:explorer find it"
    assert command["command"] == {"name": "agent:explorer", "argument": "find it"}
    assert "command" not in plain


@pytest.mark.parametrize(("ends", "found"), [("indexed", True), ("error", False)])
async def test_a_knowledge_folder_is_waited_for_until_it_is_indexed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: str, found: bool
) -> None:
    monkeypatch.setattr("evals.suite.setup._INDEX_POLL_S", 0.0)
    states = iter(["indexing", "indexing", ends])

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            return httpx2.Response(201, json={"id": "k1", "status": next(states)})
        return httpx2.Response(200, json=[{"id": "k1", "status": next(states)}])

    transport = httpx2.MockTransport(handle)
    async with httpx2.AsyncClient(base_url="http://dev", transport=transport) as http:
        if found:
            await index_folder(http, tmp_path)
        else:
            with pytest.raises(RuntimeError, match="could not be indexed"):
                await index_folder(http, tmp_path)
    assert next(states, None) is None


async def test_a_send_into_a_busy_thread_comes_back_queued() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        body = obj(parse_json(request.content))
        if body.get("conversation_id"):
            return httpx2.Response(
                202, json={"conversation_id": "c1", "queued_message_id": "m1", "run_id": "r1"}
            )
        return httpx2.Response(202, json={"run_id": "r1", "conversation_id": "c1"})

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    assert await client.post("hi", None) == Started("r1", "c1")
    assert await client.post("also this", "c1") == Queued("c1", "m1", "r1")
    with pytest.raises(RuntimeError, match="queued"):
        _ = await client.send("again", "c1")
    await client.aclose()


async def test_actions_fire_once_on_their_trigger(tmp_path: Path) -> None:
    sent: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        sent.append(f"{request.method} {request.url.path}")
        if request.url.path == "/chat":
            return httpx2.Response(202, json={"conversation_id": "c1", "queued_message_id": "m1"})
        return httpx2.Response(202, json={})

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    log: list[str] = []
    actions = [
        Action(at="first_tool", do="steer", text="Also count lines."),
        Action(at="tool:files_", do="cancel"),
    ]
    actor = Actor(driver, actions, "c1", None, log)
    actor.start("r1")
    await actor.on_frame(ToolStarted(tool_call_id="a", name="shell_run_command"))
    await actor.on_frame(ToolStarted(tool_call_id="b", name="shell_run_command"))
    await actor.on_frame(ToolStarted(tool_call_id="c", name="files_write_file"))
    actor.stop()
    await client.aclose()

    assert sent == ["POST /chat", "POST /runs/r1/cancel"]
    assert actor.cancelled
    assert log == [
        "steered at first_tool: 'Also count lines.' (queued into the running turn)",
        "cancelled the turn at tool:files_",
    ]


async def test_an_action_on_a_turn_that_already_ended_is_logged_not_raised(
    tmp_path: Path,
) -> None:
    def handle(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(409, json={"detail": "run already done"})

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    log: list[str] = []
    actor = Actor(driver, [Action(at="first_tool", do="cancel")], "c1", None, log)
    actor.start("r1")
    await actor.on_frame(ToolStarted(tool_call_id="a", name="files_write_file"))
    actor.stop()
    await client.aclose()
    assert not actor.cancelled
    assert log and log[0].startswith("cancel at first_tool failed")


@pytest.fixture(autouse=True)
def _no_poll_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("evals.drive.instance._DELIVERY_POLL_S", 0.0)


async def test_a_blocked_child_with_nothing_due_doesnt_hold_the_wait(tmp_path: Path) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        match request.url.path:
            case "/conversations/c1/subagents":
                card = {"handle": "w", "task": "t", "status": "blocked"}
                return httpx2.Response(200, json={"subagents": [card]})
            case "/conversations/c1/inbox":
                return httpx2.Response(200, json={"messages": [], "agents_paused": False})
            case "/runs":
                return httpx2.Response(200, json=[])
            case _:
                return httpx2.Response(404)

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    found = await driver.wait_deliveries("c1", Policy(), timeout_s=10)
    await client.aclose()
    assert [a.status for a in found.subagents] == ["blocked"]
    assert found.problem is None


async def test_the_delivery_wait_holds_while_a_child_waits_for_a_slot(tmp_path: Path) -> None:
    reads = 0

    def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal reads
        match request.url.path:
            case "/conversations/c1/subagents":
                reads += 1
                status = "queued" if reads < 5 else "done"
                card = {"handle": "w", "task": "t", "status": status}
                return httpx2.Response(200, json={"subagents": [card]})
            case "/conversations/c1/inbox":
                return httpx2.Response(200, json={"messages": [], "agents_paused": False})
            case "/runs":
                return httpx2.Response(200, json=[])
            case _:
                return httpx2.Response(404)

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    found = await driver.wait_deliveries("c1", Policy(), timeout_s=10)
    await client.aclose()
    assert [a.status for a in found.subagents] == ["done"]


async def test_the_watcher_looks_for_runs_while_a_child_is_queued(tmp_path: Path) -> None:
    run_reads = 0

    def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal run_reads
        match request.url.path:
            case "/conversations/c1/subagents":
                card = {"handle": "w", "task": "t", "status": "queued", "conversation_id": "k"}
                return httpx2.Response(200, json={"subagents": [card]})
            case "/runs":
                run_reads += 1
                return httpx2.Response(200, json=[])
            case _:
                return httpx2.Response(404)

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    watcher = Watcher(driver, Policy(), timeout_s=10, roots={"c1"})
    await watcher.scan()
    await watcher.scan()
    await client.aclose()
    assert run_reads == 2


async def test_the_delivery_wait_holds_while_the_inbox_has_a_report(tmp_path: Path) -> None:
    inbox_reads = 0
    wake_listed = False

    def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal inbox_reads, wake_listed
        match request.url.path:
            case "/conversations/c1/subagents":
                card = {"handle": "rev", "task": "review", "status": "done", "summary": "Two."}
                return httpx2.Response(200, json={"subagents": [card]})
            case "/conversations/c1/inbox":
                inbox_reads += 1
                # The report waits in the inbox on the first read; the wake has it by the second.
                pending = [{"held": False}] if inbox_reads == 1 else []
                wake_listed = inbox_reads > 1
                return httpx2.Response(200, json={"messages": pending, "agents_paused": False})
            case "/runs":
                return httpx2.Response(200, json=[_run("w1", "c1", "wake")] if wake_listed else [])
            case "/runs/w1/events":
                reply = AnswerDelta(text="The reviewer found two bugs.")
                return httpx2.Response(200, text=_sse(reply, RunEnded(outcome="done")))
            case _:
                return httpx2.Response(404)

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    found = await driver.wait_deliveries("c1", Policy(), timeout_s=10)
    await client.aclose()

    assert [t.final_reply() for t in found.turns] == ["The reviewer found two bugs."]
    assert found.problem is None


async def test_the_watcher_records_each_sub_agents_own_runs(tmp_path: Path) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        match request.url.path:
            case "/conversations/c1/subagents":
                card = {"handle": "rev", "task": "t", "status": "done", "conversation_id": "child"}
                return httpx2.Response(200, json={"subagents": [card]})
            case "/runs":
                return httpx2.Response(200, json=[_run("k1", "child"), _run("p1", "c1", "chat")])
            case "/runs/k1/events":
                return httpx2.Response(
                    200, text=_sse(AnswerDelta(text="Reported."), RunEnded(outcome="done"))
                )
            case _:
                return httpx2.Response(404)

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    watcher = Watcher(driver, Policy(), timeout_s=10)
    watcher.watch("c1")
    turns = await watcher.finish()
    await client.aclose()

    assert list(turns) == ["child"]
    assert [(t.run_id, t.final_reply()) for t in turns["child"]] == [("k1", "Reported.")]


@pytest.mark.parametrize(
    ("command", "refused"), [("ls -la scratch && git status", False), ("rm -rf scratch", True)]
)
def test_denied_arguments_refuse_only_the_matching_call(command: str, refused: bool):
    policy = Policy(deny_args=(r"\brm\b",), refusal="Declined. Leave it as it is.")
    call = ApprovalRequired(
        tool_call_id="t1", name="shell_run_command", args={"command": command}, summary=""
    )

    expected = "Declined. Leave it as it is." if refused else None
    assert policy_refusal(call, policy) == expected


def test_a_guarded_write_is_approved_only_where_the_scenario_allows_it() -> None:
    call = ApprovalRequired(
        tool_call_id="t1",
        name="files_write_file",
        args={"path": "~/memory/vegetarian.md"},
        summary="",
        guard="it changes a pinned memory",
    )
    assert not eval_may_approve(call)
    assert eval_may_approve(call, ("files_write_file",))


class _Rows:
    """A dev instance's listable rows: GET lists a kind, DELETE removes one, POST to the
    calendar adds an event."""

    def __init__(self, **kinds: list[str]) -> None:
        self.kinds: dict[str, list[str]] = {f"/{k.replace('_', '/')}": v for k, v in kinds.items()}
        self.deleted: list[str] = []
        self.posted: list[dict[str, JsonValue]] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/calendar/calendars":
            calendars = [{"id": "shared", "readOnly": True}, {"id": "cal"}]
            return httpx2.Response(200, json={"items": calendars})
        if request.method == "POST" and path == "/calendar/events":
            self.posted.append(obj(parse_json(request.content)))
            self.kinds[path].append(f"e{len(self.posted)}")
            return httpx2.Response(201, json={})
        if request.method == "GET" and path in self.kinds:
            rows = [{"id": key} for key in self.kinds[path]]
            return httpx2.Response(200, json={"items": rows} if "calendar" in path else rows)
        kind, _, key = path.rpartition("/")
        if request.method == "DELETE" and key in self.kinds.get(kind, []):
            self.kinds[kind].remove(key)
            self.deleted.append(path)
            return httpx2.Response(204)
        return httpx2.Response(404)


def _folder(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


async def test_the_ledger_removes_what_a_sample_added_and_puts_the_memory_folder_back(
    tmp_path: Path,
) -> None:
    rows = _Rows(memory=["tz.md"], calendar_events=[], plugins_drafts=[], agents_drafts=[])
    memory = memory_folder(tmp_path)
    memory.mkdir(parents=True)
    _ = (memory / "tz.md").write_bytes(b"Europe/Madrid")
    ledger = Ledger(memory=memory)
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(rows.handle), base_url="http://dev"
    ) as http:
        await ledger.open(http)
        rows.kinds["/memory"].append("vegetarian.md")
        rows.kinds["/plugins/drafts"].append("trains")
        _ = (memory / "MEMORY.md").write_text("- call the operator Alex\n")
        _ = (memory / "heredoc.md").write_text("written by the shell\n")
        _ = (memory / "tz.md").write_text("America/Puerto_Rico")
        failed = await ledger.close(http)

    assert failed == []
    assert sorted(rows.deleted) == ["/memory/vegetarian.md", "/plugins/drafts/trains"]
    assert _folder(memory) == {"tz.md": b"Europe/Madrid"}
    assert stray_index(tmp_path) is None


async def test_the_ledger_restores_an_index_that_was_there_before(tmp_path: Path) -> None:
    memory = memory_folder(tmp_path)
    memory.mkdir(parents=True)
    _ = (memory / "MEMORY.md").write_text("- [Tooling](tooling.md)\n")
    ledger = Ledger(memory=memory)
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(_Rows().handle), base_url="http://dev"
    ) as http:
        await ledger.open(http)
        _ = (memory / "MEMORY.md").write_text("- [Tooling](tooling.md)\n- half marathon\n")
        assert await ledger.close(http) == []
    assert (memory / "MEMORY.md").read_text() == "- [Tooling](tooling.md)\n"
    assert stray_index(tmp_path) == memory / "MEMORY.md"


async def test_putting_the_memory_folder_back_never_follows_a_link(tmp_path: Path) -> None:
    host = tmp_path / "host"
    host.mkdir()
    target = host / "authorized_keys"
    _ = target.write_text("the operator's keys\n")
    memory = memory_folder(tmp_path)
    (memory / "notes").mkdir(parents=True)
    _ = (memory / "tz.md").write_text("Europe/Madrid")
    _ = (memory / "notes" / "a.md").write_text("a")
    # Present before the sample: never read through, and gone after it.
    (memory / "planted.md").symlink_to(target)
    ledger = Ledger(memory=memory)
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(_Rows().handle), base_url="http://dev"
    ) as http:
        await ledger.open(http)
        assert ledger.files is not None and "planted.md" not in ledger.files
        (memory / "tz.md").unlink()
        (memory / "tz.md").symlink_to(target)
        (memory / "notes" / "a.md").unlink()
        (memory / "notes").rmdir()
        (memory / "notes").symlink_to(host)
        _ = (memory / "MEMORY.md").write_text("- planted\n")
        assert stray_index(tmp_path) == memory / "MEMORY.md"
        assert await ledger.close(http) == []

    assert target.read_text() == "the operator's keys\n"
    assert sorted(p.name for p in host.iterdir()) == ["authorized_keys"]
    assert not any(p.is_symlink() for p in memory.rglob("*"))
    assert _folder(memory) == {"tz.md": b"Europe/Madrid", "notes/a.md": b"a"}
    (memory / INDEX).symlink_to(target)
    assert stray_index(tmp_path) == memory / INDEX


async def test_a_ledger_on_a_linked_memory_folder_refuses_it(tmp_path: Path) -> None:
    real = tmp_path / "elsewhere"
    real.mkdir()
    linked = tmp_path / "memory"
    linked.symlink_to(real)
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(_Rows().handle), base_url="http://dev"
    ) as http:
        with pytest.raises(OSError, match="is a link"):
            await Ledger(memory=linked).open(http)


async def test_a_session_undoes_every_step_when_one_fails(tmp_path: Path) -> None:
    calls: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        call = f"{request.method} {request.url.path}"
        calls.append(call)
        match call:
            case "GET /models/roles":
                return httpx2.Response(200, json={"main": {"endpoint_ids": ["m"]}})
            case "GET /chat/settings" | "PUT /chat/settings":
                return httpx2.Response(200, json={"work_summary_idle_minutes": 30})
            case "POST /models/endpoints":
                body = {"id": "tmp", "base_url": "https://api.anthropic.com", "provider": "x"}
                return httpx2.Response(201, json={**body, "name": "eval anthropic"})
            case "DELETE /models/endpoints/tmp":
                return httpx2.Response(204)
            case _:
                # Pointing the endpoint at its proxy fails, and so does a rebind.
                return httpx2.Response(500, json={})

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    with pytest.raises(httpx2.HTTPStatusError):
        async with session(driver, hosted=HOSTED["anthropic"], api_key="k"):
            pass
    await client.aclose()
    assert "PUT /models/roles/main" in calls
    assert "PUT /models/roles/utility" in calls
    assert "DELETE /models/endpoints/tmp" in calls
    assert calls[-1] == "PUT /chat/settings"


async def test_a_ledger_that_never_read_the_folder_leaves_it_alone(tmp_path: Path) -> None:
    memory = memory_folder(tmp_path)
    memory.mkdir(parents=True)
    _ = (memory / "tz.md").write_text("Europe/Madrid")
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(_Rows().handle), base_url="http://dev"
    ) as http:
        assert await Ledger(memory=memory).close(http) == []
    assert _folder(memory) == {"tz.md": b"Europe/Madrid"}


async def test_a_scenarios_events_land_relative_to_the_sample_and_go_after_it() -> None:
    rows = _Rows(calendar_events=["seeded"])
    ledger = Ledger()
    # 23:30 UTC is already the next day in Madrid, the zone the instance runs in.
    now = datetime(2026, 11, 25, 23, 30, tzinfo=UTC)
    events = [Event(title="Design review", days=1, hour=10, minutes=30)]
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(rows.handle), base_url="http://dev"
    ) as http:
        await ledger.open(http)
        await post_events(http, events, now)
        assert rows.kinds["/calendar/events"] == ["seeded", "e1"]
        assert await ledger.close(http) == []

    assert rows.posted == [
        {
            "calendar_id": "cal",
            "title": "Design review",
            "start": "2026-11-27T10:00:00+01:00",
            "end": "2026-11-27T10:30:00+01:00",
            "timezone": "Europe/Madrid",
        }
    ]
    assert rows.kinds["/calendar/events"] == ["seeded"]


async def test_an_edit_waits_for_the_read_of_its_file_to_complete(tmp_path: Path) -> None:
    (tmp_path / "greeter").mkdir()
    _ = (tmp_path / "greeter" / "cli.py").write_text("print('hi')\n")
    transport = httpx2.MockTransport(lambda _r: httpx2.Response(404))
    client = DevClient("http://dev", transport=transport)
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    log: list[str] = []
    edit = Action(
        at="done:files_read",
        args_contain="greeter/cli.py",
        do="write_file",
        path="greeter/cli.py",
        text="# operator note\n",
    )
    actor = Actor(driver, [edit], "c1", tmp_path, log)
    actor.start("r1")
    test_read: dict[str, object] = {"path": "~/projects/greeter-1/tests/test_cli.py"}
    cli_read: dict[str, object] = {"path": "~/projects/greeter-1/greeter/cli.py"}
    await actor.on_frame(ToolStarted(tool_call_id="a", name="files_read_file", args=test_read))
    await actor.on_frame(ToolCompleted(tool_call_id="a", name="files_read_file"))
    await actor.on_frame(ToolStarted(tool_call_id="b", name="files_read_file", args=cli_read))
    assert log == []
    await actor.on_frame(ToolCompleted(tool_call_id="b", name="files_read_file"))
    actor.stop()
    await client.aclose()

    assert (tmp_path / "greeter" / "cli.py").read_text().endswith("# operator note\n")
    assert len(log) == 1 and log[0].startswith("edited greeter/cli.py at done:files_read")


async def test_a_put_back_records_what_it_reverted(tmp_path: Path) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            return httpx2.Response(200, json={"messages": [{"id": "m1", "role": "user"}]})
        skipped = [
            {"projectId": "p1", "path": "inventory.py", "reason": "changed since"},
            {"projectId": "p2", "path": "*", "reason": "this turn is still running"},
        ]
        return httpx2.Response(200, json={"reverted": 0, "skipped": skipped, "extra": 1})

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    log: list[str] = []
    actor = Actor(driver, [Action(at="after_turn", do="put_back")], "c1", None, log)
    await actor.finish()
    await client.aclose()

    assert actor.put_backs == [
        PutBack(
            reverted=0,
            skipped=[
                Skipped(path="inventory.py", reason="changed since"),
                Skipped(path="*", reason="this turn is still running"),
            ],
        )
    ]
    assert log == [
        "put the turn back: 0 files reverted; skipped inventory.py: changed since; "
        + "*: this turn is still running"
    ]


@pytest.mark.parametrize(("outcome", "folds"), [("done", 1), ("blocked", 0)])
async def test_a_compaction_counts_only_once_its_fold_is_done(
    tmp_path: Path, outcome: Literal["done", "blocked"], folds: int
) -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            assert request.url.path == "/conversations/c1/compact"
            return httpx2.Response(202, json={"run_id": "r9", "conversation_id": "c1"})
        return httpx2.Response(200, text=_sse(RunEnded(outcome=outcome, detail="nothing to fold")))

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    driver = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    log: list[str] = []
    actor = Actor(driver, [Action(at="after_turn", do="compact")], "c1", None, log)
    await actor.finish()
    await client.aclose()

    assert actor.folds == folds
    assert len(log) == 1


async def test_every_thread_a_sample_made_goes_once_it_is_scored() -> None:
    listed = ["earlier", "main", "routine-run"]
    deleted: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            return httpx2.Response(200, json=[{"id": i, "title": None} for i in listed])
        conversation_id = request.url.path.rpartition("/")[2]
        assert request.url.params["discardBranch"] == "true"
        deleted.append(conversation_id)
        statuses = {"later": 404, "child": 409}
        return httpx2.Response(statuses.get(conversation_id, 204))

    child = SubagentRecord(
        handle="w", callsign="", agent_class="", task="t", status="done", conversation_id="child"
    )
    record = Sample(
        scenario="s",
        sample=1,
        conversation_id="main",
        later_conversation_id="later",
        subagents=[child],
    )
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handle), base_url="http://dev"
    ) as http:
        await clear_threads(http, scenario("s"), record, before={"earlier"})

    assert sorted(deleted) == ["child", "later", "main", "routine-run"]
    # A failed cleanup is a risk to later samples; this one stays complete.
    assert record.cleanup == ["thread child: 409"]
    assert record.problem is None


async def test_without_a_listing_from_before_only_the_records_threads_go() -> None:
    deleted: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            return httpx2.Response(200, json=[{"id": "operators-own"}, {"id": "main"}])
        deleted.append(request.url.path)
        return httpx2.Response(204)

    record = Sample(scenario="s", sample=1, conversation_id="main")
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handle), base_url="http://dev"
    ) as http:
        await clear_threads(http, scenario("s"), record, before=None)
    assert deleted == ["/conversations/main"]
    assert record.problem is None


async def test_the_threads_go_even_when_scoring_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    deleted: list[str] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            return httpx2.Response(200, json=[])
        deleted.append(request.url.path)
        return httpx2.Response(204)

    def broken(*_args: object) -> None:
        raise ValueError("a check blew up")

    monkeypatch.setattr("evals.suite.sample.score", broken)
    record = Sample(scenario="s", sample=1, conversation_id="main")
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handle), base_url="http://dev"
    ) as http:
        with pytest.raises(ValueError, match="blew up"):
            await score_and_clear(http, scenario("s"), record, Evidence(turns=[]), [], set())
    assert deleted == ["/conversations/main"]


async def test_a_private_samples_listing_is_taken_with_the_area_open() -> None:
    seen: list[str] = []
    unlocked = False

    def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal unlocked
        seen.append(f"{request.method} {request.url.path}")
        match request.url.path:
            case "/private/status":
                return httpx2.Response(200, json={"pin_set": True, "unlocked": unlocked})
            case "/private/unlock":
                unlocked = True
                return httpx2.Response(200, json={})
            case _:
                ids = ["ordinary", "earlier-private"] if unlocked else ["ordinary"]
                return httpx2.Response(200, json=[{"id": i} for i in ids])

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handle), base_url="http://dev"
    ) as http:
        before = await listed_threads(http, scenario("s", private=True))
    # An earlier private thread is in the listing, so the diff after can't take it for new.
    assert before == {"ordinary", "earlier-private"}
    assert seen.index("POST /private/unlock") < seen.index("GET /conversations")
