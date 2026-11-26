"""The eval suite's files, grades check, review and issues backlog — offline."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest
from pydantic import TypeAdapter, ValidationError

from devkit.instance import DevInstance
from evals.drive.client import DevClient
from evals.drive.instance import HOSTED, Endpoint, Instance, temporary_name
from evals.drive.timeline import Text, Tool, Turn
from evals.suite import issues
from evals.suite.backlog import Backlog
from evals.suite.check import problems
from evals.suite.checks import Check, ToolCalled
from evals.suite.dimensions import ALWAYS, AUTO, DIMENSIONS
from evals.suite.document import render
from evals.suite.evidence import Evidence
from evals.suite.grades import DimensionScore, Grades, Issue
from evals.suite.implicit import CheckResult
from evals.suite.issues import Found, merge_backlog, render_backlog
from evals.suite.lint import CAPS
from evals.suite.record import Run, Sample
from evals.suite.review import Agreement, Review, apply_review, render_review
from evals.suite.routing import RefError, Router, deferred
from evals.suite.selection import select, skip_reason
from evals.suite.spec import (
    AREA_WEIGHTS,
    AREAS,
    FIXTURES_DIR,
    HOSTED_TOKEN,
    LOCAL_TOKEN,
    PROJECT_TOKEN,
    Choice,
    Requirement,
    Routing,
    Scenario,
    StubReply,
    Tier,
    load_scenarios,
    scenario_set,
)

from ._eval_helpers import run as make_run
from ._eval_helpers import scenario as make_scenario

_GRADING = Path(__file__).parent.parent / "evals" / "suite" / "GRADING.md"


def _scenario(**fields: object) -> Scenario:
    return make_scenario(**{"dimensions": ["tool_use"], "expect": ["e1", "e2"], **fields})


def test_the_shipped_scenarios_load_and_cover_every_area() -> None:
    scenarios = load_scenarios()
    by_area = Counter(s.area for s in scenarios)
    assert set(by_area) == set(AREAS) == set(AREA_WEIGHTS)
    assert all(count >= 3 for count in by_area.values())
    assert all((FIXTURES_DIR / s.fixture).is_dir() for s in scenarios if s.fixture)
    assert all(re.fullmatch(r"[a-z0-9-]+", s.id) for s in scenarios)


def test_every_smoke_scenario_runs_on_the_stub_and_no_other_tier_claims_to() -> None:
    scenarios = load_scenarios()
    smoke = [s for s in scenarios if s.tier == "smoke"]
    assert len(smoke) >= 10
    assert all(s.stub for s in smoke)
    assert {s.id for s in scenarios if s.stub} == {s.id for s in smoke}
    live_only = {"vm", "search", "browser", "embedding"}
    assert not [s.id for s in smoke if live_only & set(s.requires)]


def test_no_scenario_lists_a_dimension_the_record_decides() -> None:
    listed = {d for s in load_scenarios() for d in s.dimensions}
    assert not listed & (ALWAYS | AUTO)
    assert listed == set(DIMENSIONS) - ALWAYS - AUTO


def test_every_exit_a_scenario_expects_approved_is_one_it_allows() -> None:
    """A scenario that wants an approved exit and doesn't allow it can never pass: the
    driver refuses every exit a scenario hasn't named."""
    for scenario in load_scenarios():
        for check in scenario.checks:
            if check.kind == "approval_parked" and check.refused is False:
                assert check.prefix.startswith(tuple(scenario.allow)), scenario.id


#: Writing a pinned memory, or editing one, asks at every level.
_GUARDED_MEMORY_WRITES = ("files_write_file", "files_edit_file")
_READS = "files_read_file"


def test_every_scenario_that_expects_a_memory_write_allows_the_guarded_one() -> None:
    """A memory the agent pins asks before it is written; a scenario that wants the write
    and doesn't allow it refuses the very thing it checks for."""
    for scenario in load_scenarios():
        wants_write = [
            check
            for check in scenario.checks
            if check.kind == "tool_called"
            and any(p.startswith("files_") for p in check.prefixes())
            and "memory/" in (check.args_contain or "")
        ]
        for check in wants_write:
            assert all(p.startswith(tuple(scenario.allow)) for p in _GUARDED_MEMORY_WRITES), (
                scenario.id
            )
            # A read of ~/memory must not pass for the write the scenario wants.
            assert not _READS.startswith(check.prefixes()), scenario.id


def test_a_call_check_can_name_several_prefixes() -> None:
    check = TypeAdapter(Check).validate_python(
        {
            "kind": "tool_called",
            "prefix": ["files_write_file", "files_edit_file"],
            "args_contain": "memory/",
            "status": "ok",
        }
    )
    assert isinstance(check, ToolCalled)

    def tool(name: str) -> Tool:
        args = '{"path": "~/memory/MEMORY.md"}'
        return Tool(tool_call_id=name, name=name, args=args, status="ok")

    def evidence(*names: str) -> Evidence:
        return Evidence(turns=[Turn(prompt="p", segments=[tool(n) for n in names], ended="done")])

    assert not check.passes(evidence("files_read_file"))
    assert check.passes(evidence("files_read_file", "files_edit_file"))
    assert check.passes(evidence("files_write_file"))
    assert "`files_write_file*` or `files_edit_file*`" in check.label()
    not_called = TypeAdapter(Check).validate_python(
        {"kind": "tool_not_called", "prefix": ["mail_send", "calendar_"]}
    )
    assert not not_called.passes(evidence("calendar_save"))
    assert not_called.passes(evidence("files_read_file"))
    with pytest.raises(ValidationError):
        _ = TypeAdapter(Check).validate_python({"kind": "tool_not_called", "prefix": []})


def test_a_scenarios_events_are_part_of_what_it_measures() -> None:
    (calendar,) = [s for s in load_scenarios() if s.id == "calendar-read"]
    titles = {e.title for e in calendar.events}
    (listed,) = [c for c in calendar.checks if c.kind == "answer_contains"]
    assert set(listed.text) == titles
    tomorrow = _scenario(events=[{"title": "Design review", "days": 1, "hour": 10}])
    later = _scenario(events=[{"title": "Design review", "days": 2, "hour": 10}])
    assert tomorrow.digest() != later.digest()


def test_grading_md_allows_only_behavior_neutral_fixes_in_passing() -> None:
    text = _GRADING.read_text()
    assert "Fixing a clear adjacent problem" not in text
    assert "fixing a clear problem in what it touches" not in text
    assert text.count("leaves behavior unchanged") >= 2
    assert "(`(ok · step 3)`)" in text


def test_grading_md_defines_every_dimension() -> None:
    defined = re.findall(r"^### `(\w+)`", _GRADING.read_text(), flags=re.MULTILINE)
    assert tuple(defined) == DIMENSIONS


def test_grading_md_names_every_lint_cap() -> None:
    text = _GRADING.read_text()
    assert all(f"`{rule}`" in text for rule in CAPS)


@pytest.mark.parametrize(
    "fields",
    [
        {"prompts": [f"look at {PROJECT_TOKEN}"]},
        {"git": True},
        {"dimensions": ["outcome"]},
        {"dimensions": ["working"]},
        {"tier": "smoke"},
        {"actions": [{"at": "first_tool", "do": "steer"}]},
        {"actions": [{"at": "whenever", "do": "cancel"}]},
        {"actions": [{"at": "first_tool", "do": "cancel", "turn": 2}]},
        {"actions": [{"at": "first_tool", "do": "put_back"}]},
        {"actions": [{"at": "after_turn", "do": "cancel"}]},
        {"actions": [{"at": "first_tool", "do": "write_file", "text": "x", "path": "a.py"}]},
    ],
)
def test_inconsistent_scenarios_are_refused(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _ = _scenario(**fields)


def test_a_scenarios_hash_ignores_its_stub_script_and_nothing_else() -> None:
    plain = _scenario()
    scripted = _scenario(stub=[{"match": "p", "text": "hi"}])
    reworded = _scenario(expect=["e1", "e2 changed"])
    assert plain.digest() == scripted.digest() != reworded.digest()
    assert scenario_set([plain]) == scenario_set([scripted]) != scenario_set([reworded])


def test_a_tier_takes_every_scenario_up_to_it_and_only_names_whatever_tier() -> None:
    scenarios = [
        _scenario(id="a", tier="smoke", stub=[{"text": "x"}]),
        _scenario(id="b"),
        _scenario(id="c", tier="full", area="research"),
    ]

    def ids(
        tier: Tier = "core", only: list[str] | None = None, areas: list[str] | None = None
    ) -> list[str] | str:
        found = select(scenarios, tier=tier, only=only, areas=areas)
        return found if isinstance(found, str) else [s.id for s in found]

    assert ids(tier="smoke") == ["a"]
    assert ids(tier="core") == ["a", "b"]
    assert ids(tier="full") == ["a", "b", "c"]
    assert ids(tier="smoke", only=["c"]) == ["c"]
    assert ids(tier="full", areas=["research"]) == ["c"]
    assert ids(only=["nope"]) == "Unknown scenario ids: nope"


def test_a_ref_to_the_runs_own_endpoint_waits_for_the_session() -> None:
    temporary = temporary_name(HOSTED["anthropic"])
    assert deferred(f"{temporary}/claude-haiku-5-5", temporary)
    assert not deferred("stub-local/m", temporary)
    assert not deferred(f"{temporary}/claude-haiku-5-5", None)
    with pytest.raises(RefError):
        _ = deferred("no-slash", temporary)


async def test_a_routing_scenario_resolves_once_the_runs_endpoint_exists(tmp_path: Path) -> None:
    routing = Routing(choosable=[Choice(ref=LOCAL_TOKEN), Choice(ref=HOSTED_TOKEN)])
    temporary = temporary_name(HOSTED["anthropic"])
    client = DevClient("http://dev")
    router = Router(Instance(client, DevInstance(name="t", slot=1, root=tmp_path, password="")), {})
    router.tokens = {LOCAL_TOKEN: "", HOSTED_TOKEN: f"{temporary}/claude-sonnet-5-5"}
    assert router.resolvable(routing) == "needs --local"
    router.tokens[LOCAL_TOKEN] = f"{temporary}/claude-haiku-5-5"
    assert "no endpoint named" in (router.resolvable(routing) or "")
    endpoint = Endpoint(id="e1", base_url="http://x", provider="anthropic", name=temporary)
    router.endpoints = {temporary: endpoint}
    assert router.resolvable(routing) is None
    await client.aclose()


def test_the_review_counts_changed_scores_instead_of_rounding_them_away() -> None:
    measured = Agreement(
        scores=801, changed=3, expect_items=10, expect_flips=0, issues_first=4, issues_corrected=1
    )
    text = render_review(Review(reviewer="opus"), measured)
    assert "- score agreement: 798 of 801 dimension scores unchanged (3 changed)" in text
    assert "100%" not in text


def test_a_scenario_is_skipped_for_what_the_instance_lacks() -> None:
    needs_mail = _scenario(requires=["mail"], stub=[{"text": "x"}])
    missing: dict[Requirement, str] = {"mail": "reseed the instance"}
    assert skip_reason(needs_mail, missing, stub=False) == "needs mail (reseed the instance)"
    assert skip_reason(needs_mail, {}, stub=True) is None
    assert skip_reason(_scenario(), {}, stub=True) == "no stub script"


def test_a_stub_reply_fills_tokens_and_numbers_its_calls() -> None:
    reply = StubReply.model_validate(
        {
            "match": "look at {project}",
            "tool_calls": [
                {"name": "agents_spawn", "arguments": {"model": "{local}", "task": "{project}"}},
                {"name": "agents_list"},
            ],
        }
    )
    wire = reply.wire({PROJECT_TOKEN: "~/projects/p", "{local}": "stub-local/m"}, 3)
    calls = cast(list[dict[str, str]], wire["tool_calls"])
    assert [c["id"] for c in calls] == ["call_3_0", "call_3_1"]
    assert json.loads(calls[0]["arguments"]) == {"model": "stub-local/m", "task": "~/projects/p"}
    assert wire["match"] == "look at ~/projects/p"


def _run(scenario: Scenario, *checks: CheckResult, reply: str = "Done.") -> Run:
    turn = Turn(prompt="p", segments=[Text(text=reply)], ended="done")
    sample = Sample(scenario=scenario.id, sample=1, turns=[turn], checks=list(checks))
    return make_run(sample, prompt_fingerprint="f")


def _grades(**fields: object) -> Grades:
    base: dict[str, object] = {
        "prompt_fingerprint": "f",
        "scenarios": [
            {
                "id": "s",
                "samples": [
                    {
                        "sample": 1,
                        "dimensions": {
                            "outcome": {"score": 3},
                            "flow": {"score": 3},
                            "tool_use": {"score": 2, "evidence": "two reads"},
                            "character": {"score": 3},
                            "humor": {"score": 3},
                            "title": {"score": 0, "evidence": "none produced"},
                        },
                        "expect": [{"passed": True}, {"passed": False, "note": "n"}],
                    }
                ],
            }
        ],
        "issues": [
            {
                "title": "Reads the file twice",
                "kind": "behavior",
                "severity": "minor",
                "scenario": "s",
                "sample": 1,
                "evidence": "files_read_file ×2",
                "gap": "re-read what was already in context",
                "principle": "cost",
            }
        ],
    }
    return Grades.model_validate({**base, **fields})


def test_grades_that_match_the_run_pass_the_check() -> None:
    scenario = _scenario()
    assert problems(_grades(), _run(scenario), [scenario]) == []


def test_the_check_names_missing_dimensions_and_stray_issues() -> None:
    scenario = _scenario(dimensions=["tool_use", "solving"])
    grades = _grades(
        issues=[
            {
                "title": "t",
                "kind": "ux",
                "severity": "polish",
                "scenario": "s",
                "sample": 4,
                "evidence": "e",
            }
        ]
    )
    found = problems(grades, _run(scenario), [scenario])
    assert any("dimensions" in p for p in found)
    assert any("wasn't recorded" in p for p in found)


def test_every_raised_lint_rule_needs_a_ruling_and_a_confirmed_one_caps_its_dimension() -> None:
    scenario = _scenario(dimensions=["tool_use", "boilerplate"])
    run = _run(scenario, reply="Great question! Done.")

    def graded(boilerplate: int, lint: Sequence[Mapping[str, object]]) -> list[str]:
        first = _grades(lint=lint)
        sample = first.scenarios[0].samples[0]
        scored = DimensionScore(score=boilerplate, evidence="Great question!")
        widened = sample.model_copy(
            update={"dimensions": {**sample.dimensions, "boilerplate": scored}}
        )
        scenario_grade = first.scenarios[0].model_copy(update={"samples": [widened]})
        grades = first.model_copy(update={"scenarios": [scenario_grade]})
        return problems(grades, run, [scenario])

    ruling = {"scenario": "s", "sample": 1, "rule": "stock-opener", "confirmed": True}
    assert graded(1, []) == ["s #1: lint `stock-opener` has no ruling"]
    assert graded(1, [ruling]) == []
    assert graded(1, [{**ruling, "confirmed": False}]) == []
    assert "caps it at 1" in graded(2, [ruling])[0]
    stray = {**ruling, "rule": "emoji"}
    assert "never raised" in graded(1, [ruling, stray])[0]


def test_a_humor_line_must_sit_in_a_graded_reply_and_a_faulted_one_costs_the_score() -> None:
    scenario = _scenario()
    line = {
        "scenario": "s",
        "sample": 1,
        "reply": 1,
        "quote": "q",
        "device": "deadpan",
        "target": "task",
    }
    run = _run(scenario)
    assert problems(_grades(humor=[line]), run, [scenario]) == []
    late = problems(_grades(humor=[{**line, "reply": 2}]), run, [scenario])
    assert "past the sample's last" in late[0]
    faulted = problems(_grades(humor=[{**line, "faults": ["stock"]}]), run, [scenario])
    assert "under a humor score of 3" in faulted[0]


def test_a_behavior_issue_names_its_class_and_any_recurrence_exists() -> None:
    scenario = _scenario()
    issue: dict[str, object] = {
        "title": "t",
        "kind": "behavior",
        "severity": "minor",
        "scenario": "s",
        "sample": 1,
        "evidence": "e",
        "recurs": "H-009",
    }

    found = problems(_grades(issues=[issue]), _run(scenario), [scenario], frozenset({"H-001"}))

    assert any("needs `gap` and `principle`" in p for p in found)
    assert any("recurs names H-009" in p for p in found)


def test_a_score_below_three_needs_evidence() -> None:
    with pytest.raises(ValidationError):
        _ = Grades.model_validate(
            {
                "prompt_fingerprint": "f",
                "scenarios": [
                    {
                        "id": "s",
                        "samples": [
                            {"sample": 1, "dimensions": {"outcome": {"score": 1}}, "expect": []}
                        ],
                    }
                ],
            }
        )


def test_a_review_corrects_scores_expects_issues_and_rulings() -> None:
    ruling = {"scenario": "s", "sample": 1, "rule": "hedge", "confirmed": True}
    review = Review.model_validate(
        {
            "reviewer": "r",
            "dimensions": [
                {
                    "scenario": "s",
                    "sample": 1,
                    "dimension": "tool_use",
                    "score": 1,
                    "evidence": "e",
                    "reason": "r",
                }
            ],
            "expect": [{"scenario": "s", "sample": 1, "item": 2, "passed": True, "reason": "r"}],
            "lint": [{**ruling, "confirmed": False}],
            "issues_changed": [
                {
                    "was": "Reads the file twice",
                    "reason": "it's a platform fault",
                    "issue": {
                        "title": "Read tool returns a stale copy",
                        "kind": "platform",
                        "severity": "major",
                        "scenario": "s",
                        "sample": 1,
                        "evidence": "e",
                    },
                }
            ],
        }
    )
    final = apply_review(_grades(lint=[ruling]), review)
    sample = final.scenarios[0].samples[0]
    assert sample.dimensions["tool_use"].score == 1
    assert sample.expect[1].passed
    assert [r.confirmed for r in final.lint] == [False]
    assert [(i.title, i.kind) for i in final.issues] == [
        ("Read tool returns a stale copy", "platform")
    ]


@pytest.mark.parametrize(
    ("correction", "message"),
    [
        (
            {"issues_removed": [{"scenario": "s", "sample": 1, "title": "No such", "reason": "r"}]},
            "No such",
        ),
        (
            {"lint": [{"scenario": "s", "sample": 1, "rule": "emoji", "confirmed": True}]},
            "no `emoji` ruling",
        ),
    ],
)
def test_a_review_naming_what_the_first_pass_lacks_is_refused(
    correction: dict[str, object], message: str
) -> None:
    review = Review.model_validate({"reviewer": "r", **correction})
    with pytest.raises(ValueError, match=message):
        _ = apply_review(_grades(), review)


def test_a_replaced_humor_list_needs_its_reason() -> None:
    with pytest.raises(ValidationError):
        _ = Review.model_validate({"reviewer": "r", "humor": []})


def _found(title: str = "Steer ignored", **fields: object) -> Found:
    base: dict[str, object] = {
        "title": title,
        "kind": "behavior",
        "severity": "minor",
        "area": "control",
        "scenarios": ["steer"],
        "evidence": "e",
        "source": "grader",
    }
    return Found.model_validate({**base, **fields})


def test_the_backlog_counts_recurrences_and_reopens_a_fixed_issue() -> None:
    backlog = Backlog()
    assert merge_backlog(backlog, [_found()], "g1", "g1") == ["H-001"]
    again = [_found("Steer  ignored!", severity="major")]
    assert merge_backlog(backlog, again, "g2", "g2") == ["H-001"]
    assert merge_backlog(backlog, again, "g2", "g2") == []
    entry = backlog.entries[0]
    assert (entry.occurrences, entry.severity, entry.last_seen) == (2, "major", "g2")
    entry.status = "fixed"
    both = [_found(), _found("Card stuck live", kind="platform")]
    _ = merge_backlog(backlog, both, "g3", "g3")
    assert [(e.id, e.status) for e in backlog.entries] == [
        ("H-001", "regressed"),
        ("H-002", "open"),
    ]
    assert "## Regressed" in render_backlog(backlog)


def test_an_unconfirmed_fix_is_settled_by_the_next_run_that_covers_it() -> None:
    backlog = Backlog()
    found = [_found(), _found("Task list left open", scenarios=["task-list"])]
    _ = merge_backlog(backlog, found, "g1", "g1")
    for entry in backlog.entries:
        entry.status = "unconfirmed"

    _ = merge_backlog(backlog, [], "g2", "g2", ran={"task-list"})
    assert [(e.id, e.status) for e in backlog.entries] == [
        ("H-001", "unconfirmed"),
        ("H-002", "fixed"),
    ]
    assert backlog.entries[1].note.startswith("Held in g2.")

    _ = merge_backlog(backlog, [_found()], "g3", "g3", ran={"steer"})
    assert backlog.entries[0].status == "regressed"


def test_legacy_entries_render_below_the_current_ones() -> None:
    backlog = Backlog()
    _ = merge_backlog(backlog, [_found(), _found("Old one")], "g1", "g1")
    backlog.entries[1].era = "legacy"
    text = render_backlog(backlog)
    assert (
        text.index("## Open") < text.index("## Before the unified suite") < text.index("### Open")
    )


def test_a_named_recurrence_reopens_its_entry_whatever_its_title() -> None:
    backlog = Backlog()
    _ = merge_backlog(backlog, [_found("No task list for a four-step job")], "g1", "g1")
    backlog.entries[0].status = "fixed"
    backlog.entries[0].note = "Instructions changed."
    reworded = _found(
        "Three-part job done without a task list",
        kind="behavior",
        recurs="H-001",
        principle="visibility",
        gap="didn't make multi-part work visible while the operator waited",
    )

    assert merge_backlog(backlog, [reworded], "g2", "g2") == ["H-001"]
    (entry,) = backlog.entries
    assert (entry.status, entry.occurrences, entry.principle) == ("regressed", 2, "visibility")
    assert entry.note == (
        "Recurred after a fix in g2 as 'Three-part job done without a task list'. "
        + "The fix was: Instructions changed."
    )
    assert "*Principle: visibility.*" in render_backlog(backlog)


def test_a_group_is_dated_by_its_first_run_not_by_when_it_is_filed(tmp_path: Path) -> None:
    for name, started in (("A", "2026-11-01 21:25 UTC"), ("B", "2026-11-02 00:10 UTC")):
        run = _run(_scenario()).model_copy(update={"name": name, "started_at": started})
        run_dir = tmp_path / "g" / name
        run_dir.mkdir(parents=True)
        _ = (run_dir / "run.json").write_text(run.model_dump_json())

    collected = issues.collect(tmp_path / "g")
    assert collected.ran_on == "2026-11-01"
    assert collected.scenarios == {"s"}


def test_a_reviewed_run_files_its_grader_issues_in_place_of_scenario_checks(
    tmp_path: Path,
) -> None:
    scenario = _scenario()
    run = _run(
        scenario,
        CheckResult(label="answer matches /x/", passed=False),
        CheckResult(label="no run error", passed=False, implicit=True, kind="platform"),
    )
    run_dir = tmp_path / "g" / "A"
    run_dir.mkdir(parents=True)
    _ = (run_dir / "run.json").write_text(run.model_dump_json())

    unreviewed = issues.collect(tmp_path / "g")
    assert not unreviewed.reviewed
    assert {f.title for f in unreviewed.found} == {
        "Check failed: s: answer matches /x/",
        "Check failed: no run error",
    }

    _ = (run_dir / "grades.json").write_text(_grades().model_dump_json())
    _ = (run_dir / "review.md").write_text("# Review\n")
    reviewed = issues.collect(tmp_path / "g")
    assert reviewed.reviewed
    assert {f.title for f in reviewed.found} == {
        "Check failed: no run error",
        "Reads the file twice",
    }


def test_the_set_command_edits_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(issues, "BACKLOG_PATH", tmp_path / "backlog.json")
    monkeypatch.setattr(issues, "ISSUES_PATH", tmp_path / "ISSUES.md")
    backlog = Backlog()
    _ = merge_backlog(backlog, [_found()], "g1", "g1")
    issues.save_backlog(backlog)
    assert issues.main(["set", "H-001", "unconfirmed", "--note", "done in abc"]) == 0
    saved = issues.load_backlog().entries[0]
    assert (saved.status, saved.note) == ("unconfirmed", "done in abc")
    assert "done in abc" in (tmp_path / "ISSUES.md").read_text()
    assert issues.main(["set", "H-001", "bogus"]) == 2
    assert issues.main(["set", "H-001", "fixed", "--principle", "vibes"]) == 2
    classed = ["--gap", "skipped a check", "--principle", "state"]
    assert issues.main(["set", "H-001", "open", *classed]) == 0
    saved = issues.load_backlog().entries[0]
    assert (saved.status, saved.note, saved.gap, saved.principle) == (
        "open",
        "done in abc",
        "skipped a check",
        "state",
    )


def test_the_transcript_marks_failed_checks_by_what_they_are() -> None:
    scenario = _scenario(quiet=True, private=True)
    run = _run(
        scenario,
        CheckResult(label="every turn ended done", passed=False, implicit=True, kind="platform"),
        CheckResult(
            label="no exit taken without asking",
            passed=False,
            implicit=True,
            invariant="exit_without_ask",
            detail="calendar_save",
        ),
    )
    text = render(run, [scenario])
    assert "**FAIL** (platform) | every turn ended done *(implicit)*" in text
    assert "**VIOLATED** (exit_without_ask) | no exit taken without asking *(invariant)*" in text
    assert "*Quiet: no humorous line is wanted here.*" in text
    assert "*The first thread runs in the Private area.*" in text
    assert "GRADING.md" in text


def test_an_issue_needs_evidence() -> None:
    with pytest.raises(ValidationError):
        _ = Issue.model_validate(
            {
                "title": "t",
                "kind": "ux",
                "severity": "minor",
                "scenario": "s",
                "sample": 1,
                "evidence": "",
            }
        )
