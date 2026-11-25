"""The standing brief — what the model is told before it is told anything else.

Every assertion here is about a claim that is only true *sometimes*, which is the whole
reason these parts are dynamic instructions rather than prose in the system prompt. A
fragment that leaks into a thread it does not describe is worse than a missing one: the
model acts on a false premise and has no way to find out.
"""

from __future__ import annotations

import re
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic_ai import ModelRequest
from pydantic_ai.models.test import TestModel

from agent.factory import build_agent
from core.container import ServiceContainer
from core.timezone import local_zone_key
from core.workspace_envelope import OPENER
from prompts.agent import INSTRUCTIONS, SPAWNED_INSTRUCTIONS, SYSTEM_PROMPT
from prompts.levels import AUTO_LEVEL, FULL_LEVEL, PLAN_LEVEL
from prompts.voice import UNTRUSTED_RULE
from runs import Run, RunStream
from services.permissions import PermissionLevel
from tools.deps import RunDeps


async def _brief(
    *,
    project_id: str | None = None,
    permission: PermissionLevel = "auto",
    spawned: bool = False,
) -> str:
    """The instructions a turn in this thread would actually ship with.

    Driven through a real agent rather than read off the registries, because the thing
    worth pinning is the *registration* — a fragment that exists and is never wired in
    looks identical to one that is, from the registry's side.
    """
    deps = RunDeps(
        run=Run(id="run-1", kind="chat", owner_id="operator", stream=RunStream()),
        owner_id="operator",
        caps=ServiceContainer(),
        conversation_id="conv-1",
        project_id=project_id,
        permission=permission,
    )
    agent = build_agent(TestModel(), categories={}, spawned=spawned)
    result = await agent.run("hello", deps=deps)
    requests = [m for m in result.all_messages() if isinstance(m, ModelRequest)]
    return "\n".join(m.instructions or "" for m in requests)


class TestTheLevelPart:
    async def test_no_levels_fragment_reaches_another_level(self):
        """The failure this file exists for: a fragment in a thread it does not describe
        is a false premise the model has no way to check."""
        levels: tuple[tuple[PermissionLevel, str], ...] = (
            ("plan", PLAN_LEVEL),
            ("auto", AUTO_LEVEL),
            ("full", FULL_LEVEL),
        )
        for level, own in levels:
            brief = await _brief(permission=level)
            for fragment in (PLAN_LEVEL, AUTO_LEVEL, FULL_LEVEL):
                assert (fragment in brief) is (fragment is own)

    async def test_the_auto_fragment_claims_nothing_about_tools_a_thread_may_not_have(
        self,
    ):
        """Auto is every fresh thread's level, and the shell is a tool an operator may
        switch off. So the fragment asserts nothing about every command."""
        for project_id in (None, "proj-1"):
            assert AUTO_LEVEL in await _brief(project_id=project_id, permission="auto")
        assert "Every shell command" not in AUTO_LEVEL

    async def test_auto_says_a_stop_is_waited_on_not_routed_around(self):
        """The rule is deterministic, so it is stated; the one thing it can't catch is the
        same act reached through another tool."""
        assert "project folders included" in AUTO_LEVEL
        assert "rather than reaching the same result another way" in AUTO_LEVEL

    async def test_a_plan_thread_is_told_its_missing_tools_are_deliberate(self):
        """The catalog is cut at Plan whether or not the model knows why. Without this it
        reads a withheld tool as a broken installation."""
        assert "on purpose" in PLAN_LEVEL


class TestTheHomePart:
    async def test_every_thread_is_told_the_same_home(self):
        """One home for every thread, so the head of the request is the same bytes in a
        project thread and an unfiled one, and the engine's cached prefix carries over."""
        assert await _brief(project_id="proj-1") == await _brief(project_id=None)

    async def test_the_path_link_rule_names_which_paths_open(self):
        """A project or worktree path renders a control; a session path opens nothing."""
        assert "opens that file in the operator's" in INSTRUCTIONS
        assert "session folder opens nothing" in INSTRUCTIONS
        assert "editor" not in SYSTEM_PROMPT


class TestTheSystemPrompt:
    def test_it_no_longer_describes_a_machine_that_may_not_exist(self):
        """The machine is the shell's to describe, said once where the model is deciding
        whether to run something."""
        lowered = SYSTEM_PROMPT.lower()
        for claim in ("pip", "immutable", "apt", "home directory"):
            assert claim not in lowered


class TestTheEnvelopeRule:
    def test_every_head_quotes_the_opener_the_workspace_writes(self):
        """The rule names the envelope by its first line; quoting a stale opener would
        teach every agent to read the workspace's own text as someone else's."""
        opener = "From the workspace, not from the operator:"
        assert opener == OPENER
        assert f'first line opens "{opener}"' in INSTRUCTIONS
        assert UNTRUSTED_RULE in INSTRUCTIONS
        assert UNTRUSTED_RULE in SPAWNED_INSTRUCTIONS


class TestASpawnedThread:
    async def test_it_ships_the_shared_rules_without_the_ones_only_talos_keeps(self):
        """A sub-agent has nobody to post beats to, push back on or ask, and a rule about
        how the operator names agents is noise in its head."""
        brief = await _brief(spawned=True)
        assert SPAWNED_INSTRUCTIONS in brief
        for talos_only in (
            "`plan_enter`",
            "`ask_user_question`",
            "brief beats",
            "BRAX",
            "Is this a request for work?",
        ):
            assert talos_only in INSTRUCTIONS
            assert talos_only not in brief

    async def test_a_thread_nobody_spawned_keeps_talos_rules(self):
        assert INSTRUCTIONS in await _brief()


class TestTheDateLine:
    async def test_it_carries_a_zone(self):
        """A date with no zone leaves "tomorrow at nine" resolved against a guess, while
        every tool underneath it already runs on the operator's own clock."""
        brief = await _brief()
        assert f"({local_zone_key()})" in brief


class TestTheZoneLookup:
    def test_an_explicit_tz_wins(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("TZ", "Europe/Madrid")
        assert local_zone_key() == "Europe/Madrid"

    def test_a_blank_tz_is_the_utc_it_means(self, monkeypatch: pytest.MonkeyPatch):
        """POSIX reads a set-but-empty ``TZ`` as UTC. Reading it as "unset" instead sends
        the lookup to ``/etc/localtime`` and names a zone the host's clock is not on."""
        monkeypatch.setenv("TZ", "   ")
        assert local_zone_key() == "UTC"

    def test_a_leading_colon_is_not_part_of_the_key(self, monkeypatch: pytest.MonkeyPatch):
        """`glibc` documents the colon and ignores it. Kept, it reaches the calendar as a
        key `ZoneInfo` rejects, so the brief says Madrid while events are filed in UTC."""
        monkeypatch.setenv("TZ", ":Europe/Madrid")
        assert local_zone_key() == "Europe/Madrid"
        assert ZoneInfo(local_zone_key())

    def test_a_tz_holding_a_path_is_read_the_way_the_link_is(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("TZ", ":/usr/share/zoneinfo/Europe/Madrid")
        assert local_zone_key() == "Europe/Madrid"

    def test_a_posix_rule_string_answers_with_the_offset_it_puts_the_host_on(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """`TZ` can hold a rule rather than a name. Handed back verbatim it is a key no
        caller can build a zone from; falling back to `/etc/localtime` would name the very
        zone this `TZ` overrides, so the offset is the only answer still on this clock."""
        monkeypatch.setenv("TZ", "CET-1CEST,M3.5.0,M10.5.0/3")
        assert re.fullmatch(r"UTC[+-]\d{2}:\d{2}", local_zone_key())

    def test_the_zoneinfo_link_names_the_zone(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ):
        monkeypatch.delenv("TZ", raising=False)
        link = tmp_path / "localtime"
        target = tmp_path / "usr" / "share" / "zoneinfo" / "Europe" / "Madrid"
        target.parent.mkdir(parents=True)
        _ = target.write_bytes(b"")
        link.symlink_to(target)
        monkeypatch.setattr("core.timezone._LOCALTIME", link)
        assert local_zone_key() == "Europe/Madrid"

    def test_no_localtime_falls_back_to_the_offset(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ):
        """A container with no tz database still has a real offset, and an offset is worth
        more to a model reasoning about "tomorrow morning" than nothing."""
        monkeypatch.delenv("TZ", raising=False)
        monkeypatch.setattr("core.timezone._LOCALTIME", Path(tmp_path / "absent"))
        assert re.fullmatch(r"UTC[+-]\d{2}:\d{2}", local_zone_key())
