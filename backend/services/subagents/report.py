"""What crosses the link between agents of one delegation tree, and how it is framed.

A **report** comes back when a sub-agent finishes; a **message** travels between any two
agents of the tree. A **direction** (the launching agent redirecting a sub-agent) is read
but not written, so older transcripts render. The envelopes themselves
are ``core/workspace_envelope.py``'s; this module holds what each one says.

**One envelope, both roads.** A report arrives queued into a running turn or as the prompt
of a woken turn; the wording is identical so nothing downstream can tell the route.

**A report also has a structured half**, appended inside the same envelope (second section
below): findings, conflicts and per-topic coverage as data, so a fan-out of researchers
reads as a coverage map. The writer, the parser and the brief that asks for it must agree
on one format, hence the same home.
"""

from __future__ import annotations

import json
import logging
import re
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from core.serde import parse_json
from core.workspace_envelope import (
    DIRECTION_TAG,
    MESSAGE_TAG,
    REPORT_TAG,
    envelope,
    frame,
    neutralized,
    read_envelope,
)

logger = logging.getLogger(__name__)

#: Explicit that the operator has not seen the report; stripped before the transcript
#: shows it.
_REPORT_ABOUT = (
    "a sub-agent you launched has reported back, and the operator has not seen this report "
    "and is not waiting on a reply to it. Its first line says whether the work is done, "
    "blocked or failed. Carry on with whatever it unblocks, and tell the operator what "
    "matters."
)

_MESSAGE_ABOUT = (
    "another agent in your delegation tree sent you this. Weigh it against your task, which "
    "it may amend if it comes from the agent that spawned you. To answer, send a message "
    "back with `agents_message`."
)

_SENDER_LINE = re.compile(r"From `(?P<sender>[^`\n]+)`:\n")


def _body(text: str, tag: str) -> str | None:
    found = read_envelope(text)
    return found.body if found is not None and found.tag == tag else None


def report_envelope(text: str) -> str:
    """A sub-agent's report, framed as one."""
    # The note follows the heading: report_sender reads the handle from the first line.
    return envelope(REPORT_TAG, _REPORT_ABOUT, text, note_after_heading=True)


def report_body(text: str) -> str | None:
    """The report inside an envelope, or ``None`` when this is not one."""
    return _body(text, REPORT_TAG)


def report_heading(handle: str, extras: list[str], status: str) -> str:
    """A report's first line: `` `handle` (extras): status. ``, which :func:`report_sender`
    reads back."""
    named = f"`{handle}`" + (f" ({', '.join(extras)})" if extras else "")
    return f"{named}: {status}."


#: Also matches the ``Sub-agent `handle` (…) finished.`` line older reports opened with.
_REPORT_SENDER = re.compile(r"(?:Sub-agent )?`(?P<handle>[^`\n]+)`")


def report_sender(body: str) -> str | None:
    """The handle a report's heading names, or ``None`` for a body without one."""
    match = _REPORT_SENDER.match(body)
    return None if match is None else match.group("handle")


def direction_body(text: str) -> str | None:
    """The direction inside an envelope, or ``None`` when this is not one."""
    return _body(text, DIRECTION_TAG)


def message_envelope(sender: str, text: str) -> str:
    """A message from the agent ``sender`` names, framed as one."""
    return frame(MESSAGE_TAG, _MESSAGE_ABOUT, f"From `{sender}`:\n{neutralized(text)}")


def message_body(text: str) -> tuple[str, str] | None:
    """The sender and text inside a message envelope, or ``None`` when this is not one."""
    body = _body(text, MESSAGE_TAG)
    if body is None:
        return None
    match = _SENDER_LINE.match(body)
    if match is None:
        return None
    return match.group("sender"), body[match.end() :].strip()


# The report's structured half: what was established, where sources disagree, and which
# corners nobody covered, as data a fan-out of researchers can be read from.
#
# Beside the prose, never instead of it. The block sits inside the same envelope, so a
# missing or malformed one costs a panel, not a report; parsing is lenient and logs rather
# than raising because a report is all that survives a sub-agent.

#: Bounds the JSON block. Its own markers rather than a ``` fence, since a research report
#: quotes code and markdown and a delimiter a source can contain would cut it wrongly.
FINDINGS_OPEN = "<subagent-findings>"
FINDINGS_CLOSE = "</subagent-findings>"

_FINDINGS_BLOCK = re.compile(
    re.escape(FINDINGS_OPEN) + r"\s*(?P<json>.*?)\s*" + re.escape(FINDINGS_CLOSE),
    re.DOTALL,
)

Confidence = Literal["high", "medium", "low"]

#: How well a topic was covered. ``none`` is a real answer: an omitted row would make a gap
#: indistinguishable from a topic the sub-agent never thought of.
Depth = Literal["none", "thin", "adequate", "deep"]


class _Lenient(BaseModel):
    """Unknown keys are dropped: an invented field by a model writing JSON by hand should
    not discard the report's structure."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore")


class ReportSource(_Lenient):
    """Where a sub-agent read something: ``url`` for a page, ``ref`` for a passage of the
    operator's corpus, the same split as :class:`core.citations.Citation`."""

    url: str | None = None
    ref: str | None = None
    title: str | None = None


class Finding(_Lenient):
    """One thing the sub-agent established, and what it rests on.

    ``sources`` makes this a finding rather than an assertion: the count of independent
    sources is only a count if they are listed.
    """

    statement: str
    confidence: Confidence = "medium"
    sources: list[ReportSource] = []
    #: The investigation topic, matched by name against :class:`TopicCoverage.topic`. Free
    #: text, since topics are the launching agent's own words.
    topic: str | None = None


class ConflictPosition(_Lenient):
    """One side of a disagreement, and who is on it."""

    claim: str
    sources: list[ReportSource] = []


class Conflict(_Lenient):
    """A question the sources answer differently.

    Kept first-class because a summary that silently picks a side looks like sources that
    agreed. ``assessment`` says which position the sub-agent finds more credible and why.
    """

    question: str
    positions: list[ConflictPosition] = []
    assessment: str | None = None


class TopicCoverage(_Lenient):
    """How far the investigation actually got on one topic."""

    topic: str
    depth: Depth = "thin"
    source_count: int = 0
    #: What is missing, in the sub-agent's own words.
    gaps: list[str] = []


class ReportStructure(_Lenient):
    """The report as data. Every list may be empty."""

    findings: list[Finding] = []
    conflicts: list[Conflict] = []
    coverage: list[TopicCoverage] = []
    #: Questions the sub-agent could not settle, including any it was not equipped to.
    unresolved: list[str] = []


#: Appended to the briefs of sub-agents whose reports merit a panel. Explicit that the prose
#: comes first, or a sub-agent replacing its report with JSON would destroy what the
#: launching agent reads.
FINDINGS_INSTRUCTION = (
    "End your report with a machine-readable summary of it, after your prose and never "
    f"instead of it. Put it between {FINDINGS_OPEN} and {FINDINGS_CLOSE}, as one JSON "
    "object with these keys, each a list and each allowed to be empty:\n"
    '- "findings": {"statement", "confidence" (high|medium|low), "topic", '
    '"sources": [{"url", "ref", "title"}]} — one per thing you established, with every '
    "source you established it from, not just the best one.\n"
    '- "conflicts": {"question", "positions": [{"claim", "sources"}], "assessment"} — '
    "one per question your sources answered differently. A disagreement left out reads as "
    "agreement, so say in `assessment` which you find more credible and why.\n"
    '- "coverage": {"topic", "depth" (none|thin|adequate|deep), "source_count", "gaps"} '
    "— one per topic you were asked about, including the ones you got nowhere on. A "
    '"none" row is more useful than a missing one.\n'
    '- "unresolved": plain strings, the questions you could not settle.\n'
    "Everything in it must also be in your prose. It is the same report read by "
    "something that cannot read prose, not a second, shorter report."
)


def findings_block(structure: ReportStructure) -> str:
    """``structure`` as the block a report ends with: the writer's half of the parser below."""
    payload = structure.model_dump(mode="json", exclude_none=True)
    return f"{FINDINGS_OPEN}\n{json.dumps(payload, indent=2)}\n{FINDINGS_CLOSE}"


def report_structure(text: str) -> ReportStructure | None:
    """The structured block inside a report, or ``None`` when there isn't a usable one.

    Takes the report with or without its envelope.

    **Never raises.** A missing, broken or non-object block costs a panel and nothing else;
    the prose is untouched. Failures are logged because a persistently unparseable block
    means the brief needs rewording.
    """
    match = _FINDINGS_BLOCK.search(text)
    if match is None:
        return None
    try:
        payload = parse_json(match.group("json"))
    except ValueError as exc:
        logger.info("subagents: report findings block was not JSON (%s)", exc)
        return None
    if not isinstance(payload, dict):
        logger.info("subagents: report findings block was not an object")
        return None
    try:
        return ReportStructure.model_validate(payload)
    except ValidationError as exc:
        logger.info("subagents: report findings block did not validate (%s)", exc)
        return None


def report_prose(text: str) -> str:
    """The report with its structured block taken out, which is what a human reads.

    The operator gets the prose and the panel the structure; the model still sees the whole
    envelope, being the one reader that can use both.
    """
    return _FINDINGS_BLOCK.sub("", text).strip()
