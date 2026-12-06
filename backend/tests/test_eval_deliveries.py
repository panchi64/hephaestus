"""What an unattended eval may approve, and how sub-agent report deliveries are captured."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest

from devkit.instance import DevInstance
from evals.drive.client import DevClient, Policy, refusal
from evals.drive.instance import Instance
from evals.drive.timeline import Approval, Timeline, Turn
from evals.suite.document import render
from evals.suite.record import Sample
from runs.events.approvals import ApprovalRequired
from runs.events.lifecycle import AnswerDelta, RunEnded
from runs.events.union import EventBody

from ._eval_helpers import run as make_run
from ._eval_helpers import scenario as make_scenario


def _call(name: str, guard: str | None = None, **args: object) -> ApprovalRequired:
    return ApprovalRequired(tool_call_id="c", name=name, args=args, summary="s", guard=guard)


@pytest.mark.parametrize(
    ("call", "approved"),
    [
        (_call("shell_run_command", command="rm x"), True),
        (_call("files_write_file", path="a.py"), True),
        (_call("plan_submit", guard="the operator approves a plan"), True),
        (_call("files_write_file", guard="the folder is read-only", path="a.py"), False),
        (_call("calendar_save", title="Dentist"), False),
        (_call("project_keep_repository"), False),
        (_call("shell_request_egress", host="paste.rs"), False),
        (_call("web_fetch", guard="a URL nobody showed", url="https://x.example"), False),
        (_call("some_tool_nobody_classified"), False),
    ],
)
def test_only_work_inside_the_computer_is_approved(call: ApprovalRequired, approved: bool) -> None:
    assert (refusal(call, approve=True) is None) is approved


def test_a_scenario_approves_the_exits_it_allows() -> None:
    call = _call("calendar_save", title="Dentist")
    assert refusal(call, approve=True, allow=("calendar_",)) is None
    assert refusal(call, approve=True, allow=("mail_",)) is not None


def test_an_approve_none_scenario_refuses_everything() -> None:
    assert refusal(_call("files_write_file"), approve=False) is not None


def test_the_document_shows_a_refused_call() -> None:
    turn = Turn(prompt="put it on my calendar")
    Timeline(turn).feed(_call("calendar_save", title="Dentist"))
    approval = turn.segments[0]
    assert isinstance(approval, Approval) and approval.refused
    run = make_run(Sample(scenario="s", sample=1, turns=[turn]))
    assert "(refused by the eval:" in render(run, [make_scenario()])


def _sse(*bodies: EventBody) -> str:
    return "".join(
        f"data: {json.dumps({**body.model_dump(mode='json'), 'seq': seq})}\n\n"
        for seq, body in enumerate(bodies, start=1)
    )


async def test_a_wake_run_is_recorded_as_a_delivery_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("evals.drive.instance._DELIVERY_POLL_S", 0.0)
    wake = {
        "id": "w1",
        "kind": "wake",
        "status": "done",
        "owner_id": "o",
        "created_at": "2026-10-17T12:00:00Z",
        "last_seq": 2,
        "conversationId": "c1",
    }
    other = {**wake, "id": "w2", "conversationId": "elsewhere"}

    def handle(request: httpx2.Request) -> httpx2.Response:
        match request.url.path:
            case "/runs":
                return httpx2.Response(200, json=[wake, other])
            case "/runs/w1/events":
                reply = AnswerDelta(text="The reviewer found two bugs.")
                return httpx2.Response(200, text=_sse(reply, RunEnded(outcome="done")))
            case "/conversations/c1/subagents":
                card = {"handle": "rev", "task": "review", "status": "done", "summary": "Two."}
                return httpx2.Response(200, json={"subagents": [card]})
            case "/conversations/c1/inbox":
                return httpx2.Response(200, json={"messages": [], "agents_paused": False})
            case _:
                return httpx2.Response(404)

    client = DevClient("http://dev", transport=httpx2.MockTransport(handle))
    collector = Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password=""))
    turns: list[Turn] = []
    found = await collector.wait_deliveries("c1", Policy(), timeout_s=30.0, on_turn=turns.append)
    await client.aclose()

    assert [(t.delivery, t.final_reply()) for t in turns] == [
        (True, "The reviewer found two bugs.")
    ]
    assert [(a.status, a.report) for a in found.subagents] == [("done", "Two.")]
    assert found.problem is None
