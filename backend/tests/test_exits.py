"""Each tool's reach, and the read-only catalog it makes possible.

`services/exits.py` names every core tool as a literal, because `tools/` sits above
`services/`. The literal is checked against the catalog a real run resolves, in both
directions. The direction that rots is the second: a tool added without a reach would be
treated as an exit, withheld from Plan and asked about at Auto, and nothing would say so.
"""

from __future__ import annotations

from services.exits import (
    CHASSIS_TOOLS,
    Reach,
    classified_names,
    declared_reach,
    exit_reason,
    reach_of,
)
from services.permissions import PERMISSION_LEVELS, PLANNING_TOOLS
from services.tool_policy import (
    effective_disabled_tools,
    permission_disabled_tools,
    set_tool_enabled,
)
from tools.catalog import tool_catalog

from ._helpers import full_tool_categories
from .test_tool_policy import agent_visible, make_store, stub_offline

OWNER = "operator"


def _catalog_names() -> set[str]:
    return {t.name for t in tool_catalog(full_tool_categories())}


def _classified() -> set[str]:
    return {name for names in classified_names().values() for name in names}


class TestEveryToolIsClassified:
    def test_every_classified_name_is_a_real_tool(self):
        assert _classified() <= _catalog_names()

    def test_every_real_tool_is_classified(self):
        assert _catalog_names() <= _classified()

    def test_the_chassis_tools_are_classified_outside_the_catalog(self):
        assert CHASSIS_TOOLS == {"run_code": Reach.READ, "load_capability": Reach.READ}
        assert reach_of("run_code") is Reach.READ
        assert reach_of("load_capability") is Reach.READ
        assert not set(CHASSIS_TOOLS) & _catalog_names()

    def test_no_tool_has_two_reaches(self):
        total = sum(len(names) for names in classified_names().values())
        assert total == len(_classified())

    def test_every_reach_is_used(self):
        assert all(names for names in classified_names().values())


class TestReach:
    def test_the_vm_is_inside(self):
        for name in ("shell_run_command", "shell_start_command"):
            assert reach_of(name) is Reach.INSIDE
        assert reach_of("files_write_file") is Reach.INSIDE

    def test_acting_as_the_operator_is_an_exit(self):
        for name in ("mail_mark", "calendar_save", "browse_click", "vault_get"):
            assert reach_of(name) is Reach.EXIT

    def test_an_external_tool_is_the_trust_lists_to_answer(self):
        assert reach_of("external_acme_deploy") is None

    def test_any_other_unknown_name_is_an_exit(self):
        assert reach_of("brand_new_tool") is Reach.EXIT

    def test_a_toolset_may_state_its_own_tools_reach(self):
        assert declared_reach({"reach": "inside"}) is Reach.INSIDE
        assert declared_reach({"reach": "nonsense"}) is None
        assert declared_reach(None) is None

    def test_an_exit_says_what_it_reaches(self):
        assert exit_reason("calendar_save") == "it changes your calendar"
        assert exit_reason("unknown_tool") == "it acts outside your computer"


class TestPlanNarrowsTheCatalog:
    def test_only_plan_withholds_anything(self):
        for level in PERMISSION_LEVELS - {"plan"}:
            assert permission_disabled_tools(level) == frozenset()
        assert permission_disabled_tools("plan")

    def test_an_unknown_level_is_read_only(self):
        assert permission_disabled_tools("nonsense") == permission_disabled_tools("plan")

    def test_plan_keeps_every_read_and_the_planning_surfaces(self):
        withheld = permission_disabled_tools("plan")
        assert not withheld & classified_names()[Reach.READ]
        assert not withheld & PLANNING_TOOLS
        assert {"plan_submit", "tasks_write"}.isdisjoint(withheld)

    def test_plan_withholds_everything_that_changes_something(self):
        """The file tools stay, held to the plan file by the files toolset."""
        assert {
            "mail_send",
            "shell_run_command",
            "vault_get",
        } <= permission_disabled_tools("plan")


class TestWhatAPlanTurnActuallySees:
    async def test_the_agent_is_offered_reads_and_both_planning_surfaces(self):
        visible = await agent_visible(permission_disabled_tools("plan"))
        assert {"files_read_file", "web_search", "platform_search"} <= visible
        assert {"tasks_write", "plan_enter", "plan_submit", "ask_user_question"} <= visible
        assert "files_write_file" in visible
        assert not {"shell_run_command", "mail_send"} & visible


class TestTheUnion:
    async def test_the_level_is_not_one_of_them(self):
        """Applied live at the gate rather than unioned, so plan mode can be entered and
        left inside a turn without lifting the operator's own holds."""
        store = make_store()
        _ = await set_tool_enabled(store, OWNER, "files_write_file", False)
        disabled = await effective_disabled_tools(store, stub_offline(frozenset()), OWNER)
        assert "files_write_file" in disabled
        assert permission_disabled_tools("plan") - disabled
