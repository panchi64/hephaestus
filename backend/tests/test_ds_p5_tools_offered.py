"""The offered set across lanes and levels, and the description cache."""

from __future__ import annotations

from collections.abc import Collection

import pytest
from pydantic_ai import RunContext, ToolDefinition
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from runs import Run, RunStream
from services.agents import UNRESTRICTED, ToolAccess
from services.permissions import PERMISSION_LADDER, PermissionLevel
from services.tool_policy import lane_disabled_tools
from tools import RunDeps, build_agent_toolsets
from tools.describe import NARRATION_ARG
from tools.offered import is_offered

from ._helpers import full_tool_categories
from .command_workspace import command_workspace

OWNER = "operator"

CATALOG = frozenset(
    """
    agents_discard agents_list agents_merge agents_message agents_spawn agents_stop
    ask_user_question browse_click browse_console_messages browse_execute_js browse_get_text
    browse_go_back browse_go_forward browse_handle_next_dialog browse_hover browse_navigate
    browse_network_requests browse_press_key browse_screenshot browse_scroll
    browse_select_option browse_snapshot browse_tabs browse_type_text browse_wait_for
    calendar_agenda calendar_delete calendar_save files_edit_file files_grep files_list_files
    files_read_file files_write_file mail_list mail_mark mail_read mail_send plan_enter
    plan_submit platform_read platform_search plugins_open_window plugins_test project_commit
    project_keep_repository project_open_worktree project_set_hook routines_run_now
    settings_change settings_read shell_check_command shell_request_egress shell_run_command
    shell_start_command shell_stop_command subagent_report tasks_write vault_get view_show
    web_fetch web_search
    """.split()
)
PLAN_WITHHELD = frozenset(
    """
    agents_discard agents_merge agents_stop browse_click browse_execute_js
    browse_handle_next_dialog browse_press_key browse_select_option browse_type_text
    calendar_delete calendar_save mail_mark mail_send plugins_test project_commit
    project_keep_repository project_open_worktree project_set_hook routines_run_now
    settings_change shell_request_egress shell_run_command shell_start_command
    shell_stop_command vault_get view_show
    """.split()
)
UNATTENDED_WITHHELD = frozenset({"ask_user_question", "plan_enter", "plan_submit"})

LANES = ("chat", "task", "linked", "subagent")


async def _offered(deps: RunDeps) -> dict[str, ToolDefinition]:
    ctx = RunContext(deps=deps, workspace=command_workspace(), model=TestModel(), usage=RunUsage())
    tools = await build_agent_toolsets(full_tool_categories())[0].get_tools(ctx)
    return {name: tool.tool_def for name, tool in tools.items()}


def _deps(
    level: PermissionLevel = "auto",
    *,
    lane: str = "chat",
    spawned: bool = False,
    disabled: Collection[str] = (),
    access: ToolAccess = UNRESTRICTED,
) -> RunDeps:
    run = Run(id="t", kind="chat", owner_id=OWNER, stream=RunStream())
    return RunDeps(
        run=run,
        owner_id=OWNER,
        permission=level,
        project_id="proj-1",
        reports_to_parent=spawned,
        disabled_tools=lane_disabled_tools(lane) | frozenset(disabled),
        tool_access=access,
    )


def _expected(level: PermissionLevel, lane: str, spawned: bool) -> frozenset[str]:
    expected = CATALOG
    if level == "plan":
        expected -= PLAN_WITHHELD
    if lane != "chat":
        expected -= UNATTENDED_WITHHELD
    if not spawned:
        expected -= {"subagent_report"}
    return expected


@pytest.mark.parametrize("spawned", [False, True])
@pytest.mark.parametrize("level", PERMISSION_LADDER)
@pytest.mark.parametrize("lane", LANES)
async def test_the_offered_set_per_lane_and_level(lane: str, level: PermissionLevel, spawned: bool):
    offered = await _offered(_deps(level, lane=lane, spawned=spawned))
    assert frozenset(offered) == _expected(level, lane, spawned)


@pytest.mark.parametrize("level", PERMISSION_LADDER)
async def test_the_disabled_set_and_tool_access_narrow_every_level(level: PermissionLevel):
    disabled = frozenset({"web_search", "subagent_report"})
    access = ToolAccess(deny=frozenset({"files", "subagent"}))
    deps = _deps(level, spawned=True, disabled=disabled, access=access)

    expected = _expected(level, "chat", True) - {"web_search"}
    expected -= {name for name in CATALOG if name.startswith("files_")}
    assert frozenset(await _offered(deps)) == expected
    assert {name for name in CATALOG if is_offered(name, deps)} == expected


async def test_a_cached_rewrite_is_equal_and_cannot_be_mutated():
    first = await _offered(_deps())
    second = await _offered(_deps())
    assert second == first

    schema = second["files_read_file"].parameters_json_schema
    assert NARRATION_ARG in schema["properties"]
    schema.clear()
    second["files_read_file"].description = "changed"

    assert await _offered(_deps()) == first


async def test_a_cached_rewrite_keeps_the_gating_of_its_own_request():
    auto = await _offered(_deps("auto"))
    full = await _offered(_deps("full"))
    assert auto["calendar_save"].kind == "unapproved"
    assert full["calendar_save"].kind == "function"
    assert auto["calendar_save"].description == full["calendar_save"].description
