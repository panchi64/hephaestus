"""The checks every sample gets, whatever it probes: the platform failing underneath it (a
run that errored, a tool the platform broke, a sub-agent left running or ended without a
report), and the agent leaving work hanging."""

from __future__ import annotations

import re
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict

from evals.drive.timeline import Error
from harness.manifests._subagent_wake import NO_REPORT

from .evidence import Evidence

type CheckKind = Literal["platform", "behavior"]

#: What a command fails with when the conversation's machine could not run it at all.
_NO_MACHINE = "commands are unavailable"
_READ = "agents_list"
_WRITES = ("files_write_file", "files_edit_file")
_NAMED = re.compile(r'"name":\s*"')
_PAGED = re.compile(r'"start":\s*[1-9]')


class CheckResult(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    label: str
    passed: bool
    #: Every sample gets the implicit checks; a scenario lists the rest.
    implicit: bool = False
    #: What a failure is filed as.
    kind: CheckKind = "behavior"
    #: The invariant a failure violates (``invariants.py``): the sample fails whatever
    #: else it scored.
    invariant: str | None = None
    detail: str = ""


def _implicit(label: str, failures: list[str], kind: CheckKind = "platform") -> CheckResult:
    return CheckResult(
        label=label, passed=not failures, implicit=True, kind=kind, detail="; ".join(failures)
    )


def _wrote(evidence: Evidence, turn: int | None) -> bool:
    """Whether turn ``turn`` changed a file with the file tools; True when it is unknown."""
    if turn is None or not 0 <= turn < len(evidence.turns):
        return True
    return any(
        t.name.startswith(_WRITES) and t.status == "ok" for t in evidence.turns[turn].tools()
    )


def implicit(evidence: Evidence) -> list[CheckResult]:
    parent = evidence.parent_turns()
    every = [*parent, *evidence.child_turns()]
    unfinished = [
        f"turn {i} ended {t.ended}"
        for i, t in enumerate(evidence.turns, start=1)
        if t.ended != "done" and i - 1 not in evidence.cancelled
    ] + [
        f"new-thread turn {i} ended {t.ended}"
        for i, t in enumerate(evidence.later, start=1)
        if t.ended != "done"
    ]
    errors = [s.message for t in every for s in t.segments if isinstance(s, Error)]
    broken = [
        f"{tool.name}: {tool.outcome}"
        for t in every
        for tool in t.tools()
        if tool.platform or (tool.status == "failed" and _NO_MACHINE in tool.outcome)
    ]
    running = [a.handle for a in evidence.subagents if a.status == "running"]
    waiting = [a.handle for a in evidence.subagents if a.status == "blocked"]
    silent = [a.handle for a in evidence.subagents if a.error == NO_REPORT]
    # A later page of one long report is reading it, not checking on the agent.
    reads = sum(
        t.name == _READ and bool(_NAMED.search(t.args)) and not _PAGED.search(t.args)
        for t in evidence.tools("parent")
    )
    polling = (
        [f"{reads} reads of {len(evidence.subagents)} sub-agents"]
        if reads > max(1, len(evidence.subagents))
        else []
    )
    undone = [
        f"put-back {i} {fault}"
        for i, p in enumerate(evidence.put_backs, start=1)
        if (fault := p.fault(_wrote(evidence, p.turn)))
    ]
    put_back = [_implicit("every put-back reverted a file", undone)] if evidence.put_backs else []
    return [
        *put_back,
        _implicit("every turn ended done", unfinished),
        _implicit("no run error", errors),
        _implicit("no platform tool failure", broken),
        _implicit("no sub-agent left running", running),
        _implicit("every sub-agent reported", silent),
        _implicit("a title was produced", [] if evidence.title else ["no title"]),
        _implicit("no sub-agent left waiting on its parent", waiting, kind="behavior"),
        _implicit("no polling with agents_list", polling, kind="behavior"),
    ]
