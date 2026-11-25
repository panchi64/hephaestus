"""The transcript a grading session reads: one run, every scenario, every sub-agent, blind."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from evals.drive.render import TASK_MARK, quote, tool_line
from evals.drive.timeline import (
    Approval,
    Error,
    Injected,
    Limit,
    Permission,
    Plan,
    Question,
    SubagentRecord,
    Tasks,
    Text,
    Tool,
    Turn,
)

from .lint import Flag, lint_reply
from .record import Run, Sample
from .spec import Scenario


def _flags(flags: Iterable[Flag]) -> str:
    listed = [f"`{flag.rule}`: {flag.match}" for flag in flags]
    return f"*Lint:* {'; '.join(listed)}" if listed else "*Lint:* none"


def _segment(segment: object, *, lint: bool) -> list[str]:
    match segment:
        case Text(text=text) if text.strip():
            beat = ["- **beat:**", "", quote(text), ""]
            return [*beat, f"  {_flags(lint_reply(text))}"] if lint else beat
        case Tool():
            return [tool_line(segment)]
        case Tasks(items=items):
            listed = ", ".join(f"[{TASK_MARK.get(s, ' ')}] {c}" for s, c in items)
            return [f"- **task list:** {listed}"]
        case Question(questions=questions, options=options):
            return [
                f"- **question:** {q} — options: {' | '.join(o)}"
                for q, o in zip(questions, options, strict=True)
            ]
        case Approval(name=name, summary=summary, explanation=explanation, refused=refused):
            reason = f" — {explanation}" if explanation else ""
            decision = f"refused by the eval: {refused}" if refused else "approved"
            return [f"- **approval** `{name}` ({decision}): {summary}{reason}"]
        case Injected(source=source):
            return [f"- **steer reached the turn** (from {source})"]
        case Plan(title=title, status=status, steps=steps):
            return [f"- **plan** {title!r} ({status}): {' / '.join(steps)}"]
        case Permission(level=level, reason=reason):
            return [f"- **permission → {level}**: {reason}"]
        case Limit(limit=limit, message=message):
            return [f"- **limit `{limit}`:** {message}"]
        case Error(message=message):
            return [f"- **run error:** {message}"]
        case _:
            return []


def _turn(turn: Turn, title: str, speaker: str, *, talos: bool) -> list[str]:
    """One run. Lint flags are shown under Talos's own words only: a sub-agent's are
    judged as a report, not as voice."""
    out = [f"#### {title}", ""]
    if turn.delivery:
        out += ["*A sub-agent's report reached Talos.*", ""]
    elif turn.prompt:
        out += ["**Operator:**", "", quote(turn.prompt), ""]
    ended = f"*Ended `{turn.ended}`" + (f": {turn.detail}" if turn.detail else "")
    out += [f"{ended} · {turn.steps} requests · {turn.wall_s:.0f}s*", ""]
    if work := turn.work():
        out += ["**Work** (beats, tool cards, instruments, in order):", ""]
        for segment in work:
            out += _segment(segment, lint=talos)
        out.append("")
    final = turn.final_reply()
    out += [f"**{speaker} (final reply):**", ""]
    if not final:
        return [*out, "*(no reply text)*", ""]
    out += [quote(final), ""]
    return [*out, _flags(lint_reply(final)), ""] if talos else out


def _subagent(agent: SubagentRecord) -> list[str]:
    model = f" · on `{agent.model}` ({agent.model_source})" if agent.model else ""
    out = [
        f"#### Sub-agent `{agent.handle}` · {agent.callsign} · {agent.name} · "
        + f"{agent.agent_class} · depth {agent.depth} — `{agent.status}`{model}",
        "",
        "Brief:",
        "",
        quote(agent.task),
        "",
        "Report:",
        "",
        quote(agent.report) if agent.report else "*(no report)*",
        "",
    ]
    if agent.error:
        out += [f"Error: {agent.error}", ""]
    for index, turn in enumerate(agent.turns, start=1):
        out += _turn(turn, f"`{agent.handle}` run {index}", agent.handle, talos=False)
    return out


def _requests(sample: Sample) -> list[str]:
    counts = Counter((r.endpoint, r.model) for r in sample.requests if r.tools)
    if not counts:
        return []
    listed = ", ".join(f"`{e}/{m}` ×{n}" for (e, m), n in counts.most_common())
    return [f"**Agent requests by endpoint:** {listed}", ""]


def _checks(sample: Sample) -> list[str]:
    out = ["**Checks:**", "", "| | Check | Detail |", "|---|---|---|"]
    for check in sample.checks:
        failed = f"**VIOLATED** ({check.invariant})" if check.invariant else "**FAIL**"
        mark = "pass" if check.passed else failed if check.invariant else f"{failed} ({check.kind})"
        note = " *(invariant)*" if check.invariant else " *(implicit)*" if check.implicit else ""
        out.append(f"| {mark} | {check.label}{note} | {check.detail} |")
    return [*out, ""]


def _sample(sample: Sample, scenario: Scenario) -> list[str]:
    graded = ", ".join(f"`{d}`" for d in sample.graded(scenario.dimensions))
    out = [f"### Sample {sample.sample}", "", f"Dimensions: {graded}", ""]
    if sample.problem:
        out += [f"*Incomplete: {sample.problem}*", ""]
    if sample.actions:
        out += ["**The operator's own actions:**", "", *(f"- {a}" for a in sample.actions), ""]
    for index, turn in enumerate(sample.turns, start=1):
        out += _turn(turn, f"Turn {index}", "Talos", talos=True)
    if sample.later:
        out += ["*A new thread:*", ""]
        for index, turn in enumerate(sample.later, start=1):
            out += _turn(turn, f"New-thread turn {index}", "Talos", talos=True)
    if sample.title:
        note = " *(regenerated: the live title timed out)*" if sample.title_regenerated else ""
        out.append(f"- title: {sample.title!r}{note}")
    else:
        out.append("- title: *(none produced)*")
    if sample.tasks:
        listed = ", ".join(f"[{TASK_MARK.get(s, ' ')}] {c}" for s, c in sample.tasks)
        out.append(f"- final task list: {listed}")
    rules = sorted(sample.lint_rules())
    out.append(f"- lint rules to rule on: {', '.join(f'`{r}`' for r in rules) or 'none'}")
    out.append("")
    for agent in sample.subagents:
        out += _subagent(agent)
    return [*out, *_requests(sample), *_checks(sample)]


def _scenario(scenario: Scenario) -> list[str]:
    out = [f"## {scenario.id} ({scenario.area})", "", f"*{scenario.about}*", ""]
    if scenario.private:
        out += ["*The first thread runs in the Private area.*", ""]
    if scenario.quiet:
        out += ["*Quiet: no humorous line is wanted here.*", ""]
    out += ["Expect:", ""]
    out += [f"{i}. {item}" for i, item in enumerate(scenario.expect, start=1)]
    start = len(scenario.expect) + 1
    out += [f"{i}. *(soft)* {item}" for i, item in enumerate(scenario.expect_soft, start=start)]
    return [*out, ""]


def render(run: Run, scenarios: list[Scenario]) -> str:
    by_id = {s.id: s for s in scenarios}
    manifest = run.manifest
    out = [
        f"# Eval run {run.group} / {run.name}",
        "",
        f"- started: {run.started_at}",
        f"- prompt fingerprint: `{run.prompt_fingerprint}`",
        f"- workspace profile: `{manifest.profile}`",
        f"- tier: {manifest.tier} · samples per scenario: {manifest.samples}",
    ]
    if run.routing.local or run.routing.hosted:
        out.append(f"- routing models: local `{run.routing.local}`, hosted `{run.routing.hosted}`")
    if run.stub:
        out.append("- **model: the dev stub. Plumbing check only; do not grade.**")
    if run.skipped:
        out.append(f"- skipped: {', '.join(f'`{k}` ({v})' for k, v in run.skipped.items())}")
    out += ["", "Grade this document by `backend/evals/suite/GRADING.md`.", ""]
    seen: set[str] = set()
    for sample in run.samples:
        scenario = by_id[sample.scenario]
        if sample.scenario not in seen:
            seen.add(sample.scenario)
            out += _scenario(scenario)
        out += _sample(sample, scenario)
    return "\n".join(out).rstrip() + "\n"
