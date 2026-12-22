"""What the operator can tell about a sub-agent from the chat that launched it: who it waits
on, which of the thread's calls was about it, and what is on its branch."""

from __future__ import annotations

from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import JsonValue

from routes.deps import app_state
from runs import Run, RunStream
from services.agents import builtin_roster
from services.projects.repo import run_git_ok
from services.subagents import LaunchedSubagent, SubagentParent
from services.subagents.links import agent_of

from ._helpers import await_parked, client_app, patch_model_resolution, swap_tool_catalog
from ._json import arr, json_body, json_list, obj, s
from .test_approval_routes import danger_categories, install_sensitive_tool
from .test_subagents_launch import launcher_of, records_of, settle_run

OWNER = "operator"
WORKER = builtin_roster()["worker"]


async def _root(app: FastAPI, project_id: str | None = None) -> str:
    return await app_state(app).conversations.create_conversation(
        OWNER, title="root", project_id=project_id
    )


async def _launch(
    app: FastAPI, root: str, *, project_id: str | None = None, worktree: bool = False
) -> LaunchedSubagent:
    return await launcher_of(app).launch(
        OWNER,
        WORKER,
        "go",
        handle="fixer",
        parent=SubagentParent(conversation_id=root, project_id=project_id),
        worktree=worktree,
    )


async def _card(client: httpx2.AsyncClient, root: str) -> dict[str, JsonValue]:
    listed = json_body(await client.get(f"/conversations/{root}/subagents"))
    return obj(arr(listed["subagents"])[0])


async def _counts(client: httpx2.AsyncClient, root: str) -> tuple[JsonValue, JsonValue]:
    rows = [obj(row) for row in json_list(await client.get("/conversations"))]
    row = next(row for row in rows if row["id"] == root)
    return row["agents_working"], row["agents_waiting"]


async def test_an_agent_parked_on_an_approval_waits_on_the_operator(
    monkeypatch: pytest.MonkeyPatch,
):
    install_sensitive_tool(monkeypatch)
    async with client_app() as (client, app):
        swap_tool_catalog(app, danger_categories())
        root = await _root(app)
        started = await _launch(app, root)
        _ = await await_parked(app, started.run_id)

        card = await _card(client, root)

        assert (card["status"], card["waiting_on"]) == ("blocked", "approval")
        assert await _counts(client, root) == (0, 1)


async def test_an_agent_blocked_on_its_parent_asks_nothing_of_the_operator(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch, output_text="ok")
    async with client_app() as (client, app):
        root = await _root(app)
        started = await _launch(app, root)
        await settle_run(app, started.run_id)
        await records_of(app).settle(started.subagent_id, status="blocked", summary="Which port?")

        card = await _card(client, root)

        assert (card["status"], card["waiting_on"]) == ("blocked", "parent")
        assert await _counts(client, root) == (0, 0)


async def test_a_finished_agent_the_operator_messages_counts_again(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch, output_text="ok")
    async with client_app() as (client, app):
        root = await _root(app)
        started = await _launch(app, root)
        await settle_run(app, started.run_id)
        await records_of(app).settle(started.subagent_id, status="done", summary="Finished.")
        assert await _counts(client, root) == (0, 0)

        # The record stays `done`: only a message from another agent reopens it.
        again = Run(
            id="again",
            kind="chat",
            owner_id=OWNER,
            conversation_id=started.conversation_id,
            stream=RunStream(),
        )
        app_state(app).runs.register(again)

        card = await _card(client, root)
        assert card["status"] in ("queued", "running")
        assert (card["run_id"], card["ended_at"]) == (again.id, None)
        assert await _counts(client, root) == (1, 0)


async def test_a_working_agent_waits_on_nobody_and_counts_for_its_thread(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch, output_text="ok")
    async with client_app() as (client, app):
        root = await _root(app)
        started = await _launch(app, root)
        await settle_run(app, started.run_id)
        await records_of(app).reopen(started.subagent_id, "run-2")

        card = await _card(client, root)

        assert (card["status"], card["waiting_on"]) == ("running", None)
        assert await _counts(client, root) == (1, 0)


async def test_the_list_names_the_threads_newest_run_after_it_has_ended(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch, output_text="ok")
    async with client_app() as (client, app):
        sent = json_body(await client.post("/chat", json={"prompt": "hi"}))
        root, first = s(sent["conversation_id"]), s(sent["run_id"])
        await settle_run(app, first)
        again = await client.post("/chat", json={"prompt": "hi", "conversation_id": root})
        second = s(json_body(again)["run_id"])
        await settle_run(app, second)

        listed = json_body(await client.get(f"/conversations/{root}/subagents"))

        assert listed["latest_run_id"] == second != first


async def test_a_replaced_report_is_served_as_prose(monkeypatch: pytest.MonkeyPatch):
    patch_model_resolution(monkeypatch, output_text="ok")
    async with client_app() as (client, app):
        root = await _root(app)
        started = await _launch(app, root)
        await settle_run(app, started.run_id)
        records = records_of(app)
        first = 'The port is 80.\n<subagent-findings>{"findings": []}</subagent-findings>'
        await records.settle(started.subagent_id, status="done", summary=first)
        await records.settle(started.subagent_id, status="done", summary="The port is 8080.")

        card = await _card(client, root)

        assert card["summary"] == "The port is 8080."
        assert arr(card["earlier_reports"])[0] == "The port is 80."


async def _project(client: httpx2.AsyncClient, tmp_path: Path) -> tuple[str, Path]:
    root = tmp_path / "api"
    root.mkdir()
    _ = (root / "hello.txt").write_text("original\n")
    for argv in (
        ("init", "-b", "main"),
        ("add", "-A"),
        ("-c", "user.name=T", "-c", "user.email=t@e", "commit", "-m", "first"),
    ):
        _ = await run_git_ok(root, *argv)
    made = await client.post("/projects", json={"name": "api", "rootPath": str(root)})
    return s(json_body(made)["id"]), root


async def test_an_agents_branch_is_shown_without_touching_its_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    patch_model_resolution(monkeypatch, output_text="ok")
    async with client_app() as (client, app):
        project_id, repo = await _project(client, tmp_path)
        root = await _root(app, project_id)
        started = await _launch(app, root, project_id=project_id, worktree=True)
        await settle_run(app, started.run_id)
        child = await launcher_of(app).worktree(OWNER, root, "fixer")
        _ = (child.path / "hello.txt").write_text("changed\n")
        _ = (child.path / "added.txt").write_text("new\n")
        before = await run_git_ok(child.path, "status", "--porcelain", root=repo)
        head = await run_git_ok(child.path, "rev-parse", "HEAD", root=repo)

        got = await client.get(f"/conversations/{started.conversation_id}/agent/changes")

        body = json_body(got)
        assert (body["filesChanged"], body["insertions"], body["deletions"]) == (2, 2, 1)
        assert {s(obj(row)["path"]) for row in arr(body["files"])} == {"hello.txt", "added.txt"}
        assert "+changed" in s(body["patch"])
        assert await run_git_ok(child.path, "status", "--porcelain", root=repo) == before
        assert await run_git_ok(child.path, "rev-parse", "HEAD", root=repo) == head
        card = await _card(client, root)
        assert (card["branch"], card["branch_state"]) == (child.branch, "open")


async def test_a_retired_branch_says_what_became_of_it_and_has_no_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    patch_model_resolution(monkeypatch, output_text="ok")
    async with client_app() as (client, app):
        project_id, repo = await _project(client, tmp_path)
        root = await _root(app, project_id)
        started = await _launch(app, root, project_id=project_id, worktree=True)
        await settle_run(app, started.run_id)
        child = await launcher_of(app).worktree(OWNER, root, "fixer")
        await app_state(app).worktrees.discard_child(
            project_id=project_id,
            root=repo,
            conversation_id=child.holder_id,
            delegation_id=child.delegation_id,
        )
        await records_of(app).settle_worktree(started.conversation_id, "merged")

        card = await _card(client, root)
        got = await client.get(f"/conversations/{started.conversation_id}/agent/changes")

        assert (card["branch"], card["branch_state"]) == (child.branch, "merged")
        assert got.status_code == 404


async def test_an_ordinary_thread_has_no_agent_changes():
    async with client_app() as (client, app):
        root = await _root(app)
        got = await client.get(f"/conversations/{root}/agent/changes")
        assert got.status_code == 404


@pytest.mark.parametrize(
    ("tool", "result", "agent"),
    [
        ("agents_spawn", {"name": "fixer", "callsign": "BRAX"}, "fixer"),
        ("agents_message", {"to": "fixer"}, "fixer"),
        ("agents_message", {"to": "main"}, None),
        ("agents_stop", {"stopped": ["fixer", "reader"]}, "fixer"),
        ("agents_stop", {"stopped": []}, None),
        ("agents_merge", {"name": "fixer", "into": "/home"}, "fixer"),
        ("agents_discard", {"name": "fixer", "branch": "b"}, "fixer"),
        ("agents_list", {"you": "main", "agents": []}, None),
        ("files_read_file", {"name": "fixer"}, None),
        ("agents_spawn", "refused", None),
    ],
)
def test_a_delegation_call_names_the_agent_it_reached(tool: str, result: object, agent: str | None):
    assert agent_of(tool, result) == agent
