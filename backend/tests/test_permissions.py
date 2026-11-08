"""The three levels, and the two halves that enforce them.

The **toolset** withholds what Plan may not call and marks what a level asks about, so the
model's request for an exit comes back undone; that half is checked through the composed
stack a real run resolves. The **decision** then rules on the call that came back
(``services/permissions/decide.py``): Plan refuses, Auto asks, Full runs, and a call only
the operator answers asks at every level.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from agent import build_chat_orchestrator
from core.db import init_db, make_engine
from core.vault import Vault
from routes.deps import app_state
from runs import Run, RunRegistry, RunStatus, RunStream
from services.conversations import ConversationBinding, ConversationStore
from services.exits import ONCE_KEY, Reach
from services.permissions import (
    ACTING_PERMISSIONS,
    DEFAULT_PERMISSION,
    PERMISSION_LADDER,
    PERMISSIONS,
    STRICTEST_PERMISSION,
    Decision,
    PermissionLevel,
    ask_reason,
    asks,
    blocked_message,
    decide,
    permission_level,
    stricter_permission,
    withheld,
)
from services.tool_policy import permission_disabled_tools
from tools import RunDeps, build_agent_toolsets

from ._helpers import (
    client_app,
    collect_sse_events,
    full_tool_categories,
    patch_model_resolution,
    settle,
)
from ._json import json_body, parse_json, s
from .command_workspace import command_workspace
from .test_chat_concurrency_guards import patch_hanging_model

OWNER = "operator"

READ = "web_search"
INSIDE = "shell_run_command"
EXIT = "vault_get"
EXTERNAL = "external_someserver_do_a_thing"
UNKNOWN = "someones_brand_new_tool"
ONCE = {ONCE_KEY: "Reads one of your private chats."}


class TestTheLevels:
    def test_there_are_three_in_order(self):
        assert PERMISSION_LADDER == ("plan", "auto", "full")
        assert set(PERMISSIONS) == set(PERMISSION_LADDER)

    def test_a_fresh_thread_starts_at_auto(self):
        assert DEFAULT_PERMISSION == "auto"

    def test_the_old_names_land_where_their_behaviour_now_lives(self):
        assert permission_level("manual") == "auto"
        assert permission_level("edit") == "auto"
        assert permission_level("yolo") == "full"

    def test_an_unreadable_level_lands_on_plan(self):
        assert permission_level("nonsense") == STRICTEST_PERMISSION == "plan"

    def test_the_levels_that_can_act(self):
        assert ACTING_PERMISSIONS == {"auto", "full"}

    def test_the_stricter_of_two_levels_permits_less(self):
        assert stricter_permission("full", "auto") == "auto"
        assert stricter_permission("auto", "plan") == "plan"
        assert stricter_permission("yolo", "nonsense") == "plan"


class TestWhatEachLevelDoesWithAReach:
    def test_plan_withholds_everything_but_reads_and_its_way_out(self):
        assert withheld("plan", INSIDE) and withheld("plan", EXIT)
        assert not withheld("plan", READ)
        assert not withheld("plan", "plan_submit") and not withheld("plan", "tasks_write")
        assert not withheld("plan", EXTERNAL)

    def test_plan_asks_about_an_external_tool_it_cannot_know_only_reads(self):
        assert asks("plan", EXTERNAL)

    def test_auto_asks_about_exits_only(self):
        assert asks("auto", EXIT) and asks("auto", UNKNOWN)
        assert not asks("auto", INSIDE) and not asks("auto", READ)
        # The operator's trust list answers for their own MCP tools.
        assert not asks("auto", EXTERNAL)

    def test_full_asks_about_nothing(self):
        assert not any(asks("full", tool) for tool in (READ, INSIDE, EXIT, UNKNOWN, EXTERNAL))

    def test_a_toolset_may_state_its_own_reach(self):
        assert asks("auto", "plugins_x_y", declared=Reach.EXIT)
        assert not asks("auto", "plugins_x_y", declared=Reach.READ)
        assert withheld("plan", "plugins_x_y", declared=Reach.INSIDE)

    def test_plan_defers_what_its_catalog_could_not_withhold_by_name(self):
        # A plugin's tool is known by its declared reach, not by the name table the catalog
        # narrows with, so it reaches the toolset; deferring it is what stops it there.
        assert asks("plan", "plugins_x_y", declared=Reach.INSIDE)
        assert not asks("plan", "plugins_x_y", declared=Reach.READ)
        assert decide("plan", "plugins_x_y") is Decision.BLOCK


class TestTheDecision:
    def test_plan_refuses_rather_than_asks(self):
        assert decide("plan", INSIDE) is Decision.BLOCK
        assert decide("plan", EXIT) is Decision.BLOCK

    def test_plan_asks_about_a_read_that_stopped_itself(self):
        assert decide("plan", READ, ONCE) is Decision.ASK

    def test_auto_asks_and_full_runs(self):
        assert decide("auto", EXIT) is Decision.ASK
        assert decide("full", EXIT) is Decision.ALLOW

    def test_auto_runs_a_read_that_stopped_itself_and_asks_about_anything_else(self):
        # A global recall pauses itself; at Auto only exits ask, so it runs. A file write
        # into a folder the thread may only read stops itself too, and that one asks.
        assert decide("auto", "platform_search") is Decision.ALLOW
        assert decide("auto", "files_write_file") is Decision.ASK
        assert decide("plan", "platform_search") is Decision.ASK

    @pytest.mark.parametrize("level", PERMISSION_LADDER)
    def test_a_plan_approval_is_the_operators_at_every_level(self, level: str):
        assert decide(level, "plan_submit") is Decision.ASK

    @pytest.mark.parametrize("level", ["auto", "full"])
    def test_a_once_only_call_asks_even_at_full(self, level: str):
        assert decide(level, READ, ONCE) is Decision.ASK

    def test_the_reason_says_what_the_exit_reaches_or_why_it_is_once_only(self):
        assert ask_reason("auto", "calendar_save", None) == "it changes your calendar"
        assert ask_reason("auto", READ, ONCE) == ONCE[ONCE_KEY]
        assert ask_reason("auto", "files_write_file", None) is None

    def test_the_refusal_names_the_level_and_the_tool(self):
        message = blocked_message("plan", INSIDE)
        assert "plan permission level" in message and INSIDE in message


async def _resolved_kinds(permission: PermissionLevel) -> dict[str, str]:
    """How a real run's composed toolset stack defines every tool it offers."""
    run = Run(id="t", kind="chat", owner_id=OWNER, stream=RunStream())
    deps = RunDeps(
        run=run,
        owner_id=OWNER,
        permission=permission,
        project_id="proj-1",
        disabled_tools=permission_disabled_tools(permission),
    )
    ctx = RunContext(deps=deps, workspace=command_workspace(), model=TestModel(), usage=RunUsage())
    tools = await build_agent_toolsets(full_tool_categories())[0].get_tools(ctx)
    return {name: tool.tool_def.kind for name, tool in tools.items()}


class TestTheToolsetMarks:
    async def test_auto_marks_exits_and_leaves_the_computer_alone(self):
        kinds = await _resolved_kinds("auto")
        assert kinds[INSIDE] == "function"
        assert kinds["files_write_file"] == "function"
        assert kinds["calendar_save"] == "unapproved"
        assert kinds[READ] == "function"

    async def test_plan_offers_reads_and_its_way_out(self):
        kinds = await _resolved_kinds("plan")
        assert INSIDE not in kinds
        # Offered to write the plan, which the files toolset holds them to.
        assert kinds["files_write_file"] == "function"
        assert kinds["tasks_write"] == "function"
        assert kinds["plan_submit"] == "function"
        assert kinds[READ] == "function"

    async def test_full_marks_nothing_of_its_own(self):
        kinds = await _resolved_kinds("full")
        assert kinds["calendar_save"] == "function"
        # A tool's own marking stays: the vault read carries `requires_approval=True`, and
        # the decision clears it a layer later.
        assert kinds[EXIT] == "unapproved"
        assert decide("full", EXIT) is Decision.ALLOW


class TestTheThreadRemembers:
    """The level lives on the conversation: set at creation, moved by the operator, and
    read back as one binding with the workspace kind and the project."""

    async def _store(self, tmp_path: Path) -> ConversationStore:
        engine = make_engine("sqlite:///:memory:")
        init_db(engine)
        vault = Vault(tmp_path / "keyfile.json")
        await vault.setup("pw")
        return ConversationStore(engine, vault)

    async def test_a_fresh_thread_starts_at_the_default_filed_or_not(self, tmp_path: Path):
        store = await self._store(tmp_path)
        for project_id in (None, "p1"):
            conversation_id = await store.create_conversation(OWNER, project_id=project_id)
            binding = await store.binding(conversation_id)
            assert binding.permission == DEFAULT_PERMISSION

    async def test_an_explicit_level_beats_the_default(self, tmp_path: Path):
        store = await self._store(tmp_path)
        conversation_id = await store.create_conversation(OWNER, permission="plan")
        assert (await store.binding(conversation_id)).permission == "plan"

    async def test_the_level_moves_and_the_rest_of_the_binding_does_not(self, tmp_path: Path):
        store = await self._store(tmp_path)
        conversation_id = await store.create_conversation(OWNER, project_id="p1")
        _ = await store.open_worktree(conversation_id)
        assert await store.set_permission_level(conversation_id, "full") == "full"
        binding = await store.binding(conversation_id)
        assert binding.permission == "full"
        assert binding.worktree
        assert binding.project_id == "p1"

    async def test_a_stored_old_name_reads_as_its_new_level(self, tmp_path: Path):
        store = await self._store(tmp_path)
        conversation_id = await store.create_conversation(OWNER)
        _ = await store.set_permission_level(conversation_id, "yolo")
        assert (await store.binding(conversation_id)).permission == "full"

    async def test_a_corrupt_stored_level_reads_as_the_strictest(self, tmp_path: Path):
        store = await self._store(tmp_path)
        conversation_id = await store.create_conversation(OWNER)
        _ = await store.set_permission_level(conversation_id, "nonsense")
        assert (await store.binding(conversation_id)).permission == STRICTEST_PERMISSION

    async def test_a_missing_thread_reads_as_the_default(self, tmp_path: Path):
        store = await self._store(tmp_path)
        assert (await store.binding("no-such-thread")).permission == DEFAULT_PERMISSION


class TestTheLiveControl:
    """Switching mid-thread is a plain send, and a Plan turn ends by being accepted."""

    async def test_a_send_carries_the_level_and_it_persists(self, monkeypatch: pytest.MonkeyPatch):
        patch_model_resolution(monkeypatch, output_text="ok")
        async with client_app() as (client, _app):
            created = await client.post("/chat", json={"prompt": "hi", "permission_level": "plan"})
            conversation_id = s(json_body(created)["conversation_id"])
            _ = await collect_sse_events(client, s(json_body(created)["run_id"]))
            detail = await client.get(f"/conversations/{conversation_id}")
            assert json_body(detail)["permission_level"] == "plan"

            again = await client.post(
                "/chat",
                json={
                    "prompt": "go on",
                    "conversation_id": conversation_id,
                    "permission_level": "full",
                },
            )
            _ = await collect_sse_events(client, s(json_body(again)["run_id"]))
            detail = await client.get(f"/conversations/{conversation_id}")
            assert json_body(detail)["permission_level"] == "full"

    async def test_a_send_without_a_level_leaves_the_thread_where_it_was(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        patch_model_resolution(monkeypatch, output_text="ok")
        async with client_app() as (client, _app):
            created = await client.post("/chat", json={"prompt": "hi", "permission_level": "plan"})
            conversation_id = s(json_body(created)["conversation_id"])
            _ = await collect_sse_events(client, s(json_body(created)["run_id"]))
            again = await client.post(
                "/chat", json={"prompt": "more", "conversation_id": conversation_id}
            )
            _ = await collect_sse_events(client, s(json_body(again)["run_id"]))
            detail = await client.get(f"/conversations/{conversation_id}")
            assert json_body(detail)["permission_level"] == "plan"

    async def test_a_send_that_is_steered_into_a_live_run_leaves_the_level_alone(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """A send onto a busy thread is queued into the run already going, which keeps
        running at the level it started at, so the stored level stays put."""
        hang, started = asyncio.Event(), asyncio.Event()
        patch_hanging_model(monkeypatch, hang, started)
        async with client_app() as (client, app):
            first = await client.post("/chat", json={"prompt": "hi", "permission_level": "plan"})
            conversation_id = s(json_body(first)["conversation_id"])
            _ = await started.wait()

            steered = await client.post(
                "/chat",
                json={
                    "prompt": "and this too",
                    "conversation_id": conversation_id,
                    "permission_level": "auto",
                },
            )
            assert steered.status_code == 202
            detail = await client.get(f"/conversations/{conversation_id}")
            assert json_body(detail)["permission_level"] == "plan"

            hang.set()
            first_run = app_state(app).runs.get(s(json_body(first)["run_id"]))
            assert first_run is not None
            await first_run.wait()

    async def test_a_queued_send_leaves_the_level_alone(self, monkeypatch: pytest.MonkeyPatch):
        hang, started = asyncio.Event(), asyncio.Event()
        patch_hanging_model(monkeypatch, hang, started)
        async with client_app() as (client, app):
            upload = await client.post(
                "/uploads", files={"file": ("note.txt", b"look at this", "text/plain")}
            )
            first = await client.post("/chat", json={"prompt": "hi", "permission_level": "plan"})
            conversation_id = s(json_body(first)["conversation_id"])
            _ = await started.wait()

            queued = await client.post(
                "/chat",
                json={
                    "prompt": "again",
                    "conversation_id": conversation_id,
                    "permission_level": "auto",
                    "attachment_ids": [json_body(upload)["id"]],
                },
            )
            assert queued.status_code == 202
            assert json_body(queued)["queued_message_id"]
            detail = await client.get(f"/conversations/{conversation_id}")
            assert json_body(detail)["permission_level"] == "plan"

            hang.set()
            await settle(app)

    async def test_an_unknown_level_is_refused_at_the_edge(self, monkeypatch: pytest.MonkeyPatch):
        patch_model_resolution(monkeypatch, output_text="ok")
        async with client_app() as (client, _app):
            for level in ("root", "yolo"):
                resp = await client.post("/chat", json={"prompt": "hi", "permission_level": level})
                assert resp.status_code == 422

    async def test_a_thread_with_no_plan_reports_none_rather_than_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        patch_model_resolution(monkeypatch, output_text="no plan here")
        async with client_app() as (client, _app):
            created = await client.post("/chat", json={"prompt": "hi", "permission_level": "plan"})
            conversation_id = s(json_body(created)["conversation_id"])
            _ = await collect_sse_events(client, s(json_body(created)["run_id"]))

            plan = await client.get(f"/conversations/{conversation_id}/plan")
            assert parse_json(plan.content) is None
            detail = await client.get(f"/conversations/{conversation_id}")
            assert json_body(detail)["permission_level"] == "plan"


def _categories(calls: list[str]) -> dict[str, FunctionToolset[RunDeps]]:
    """A command (inside) and a calendar write (an exit), neither with a marking of its
    own, so whether each runs is the level's answer alone."""
    shell: FunctionToolset[RunDeps] = FunctionToolset()
    calendar: FunctionToolset[RunDeps] = FunctionToolset()

    @shell.tool_plain
    def run_command(command: str) -> str:
        calls.append(command)
        return f"ran {command}"

    @calendar.tool_plain
    def save(title: str) -> str:
        calls.append(title)
        return f"made {title}"

    return {"shell": shell, "calendar": calendar}


async def _run_at(level: PermissionLevel, calls: list[str], tool: str | None = None) -> Run:
    """A turn whose model calls ``tool``, or every tool it is offered."""
    registry = RunRegistry()
    orchestrator = build_chat_orchestrator(
        "do it",
        model=TestModel(call_tools=[tool] if tool else "all", custom_output_text="done"),
        categories=_categories(calls),
        binding=ConversationBinding(permission=level),
    )
    run = registry.submit(kind="chat", owner_id=OWNER, orchestrator=orchestrator)
    await run.wait()
    return run


class TestATurnUnderALevel:
    async def test_auto_runs_a_change_inside_the_computer(self):
        calls: list[str] = []
        run = await _run_at("auto", calls, "shell_run_command")
        assert run.status is RunStatus.done
        assert calls

    async def test_auto_parks_an_exit(self):
        calls: list[str] = []
        run = await _run_at("auto", calls, "calendar_save")
        assert run.status is RunStatus.awaiting_input
        assert not calls
        assert "approval.required" in [e.body.type for e in run.stream.replay()]

    async def test_full_runs_the_exit(self):
        calls: list[str] = []
        run = await _run_at("full", calls, "calendar_save")
        assert run.status is RunStatus.done
        assert calls

    async def test_plan_refuses_without_asking_anyone(self):
        calls: list[str] = []
        run = await _run_at("plan", calls)
        assert run.status is RunStatus.done
        assert not calls
        assert "approval.required" not in [e.body.type for e in run.stream.replay()]
