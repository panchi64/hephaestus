"""What a fold puts back after the briefing: the files the thread was working in, its live
plan and the agents it spawned that are still working, read fresh, so the model resumes
from their current state rather than a paraphrase.

Attached to the checkpoint as typed parts (``core.parts.Restored``), one for each file, one
for the plan and one for the running agents. The files are the ones the folded history last
read or wrote through the file tools, or restored at the previous fold, so they carry over
from fold to fold. A fold stored before then held them as one framed user part, which
:func:`recent_files` still reads.

The task list needs no restoring: it rides every turn's opening request (``tools/tasks.py``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic_ai import ModelMessage, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.messages import ModelSource, ToolResultSource

from core import parts
from core.config import Settings
from core.parts import AGENTS_TOPIC, FILE_TOPIC, PLAN_TOPIC
from core.text import CHARS_PER_TOKEN_PROSE, chars_to_tokens, clip
from core.workspace_envelope import NOTE_TAG, RESTORED_FILE_TAG, header
from services.plan_mode import Plan, PlanMode
from services.subagents import SubagentLauncher, SubagentView
from tools import RunDeps
from tools.files import read_again
from tools.plan import render_plan

logger = logging.getLogger(__name__)

#: A plan in one of these states is still the thread's to carry out or revise.
_LIVE_PLAN = frozenset({"pending", "approved", "revising"})
_FILE_TOOLS = frozenset({"files_read_file", "files_write_file", "files_edit_file"})
#: A file's path in a restore stored as framed text, escaped so it could not leave the
#: attribute: its quote, any tag opener, and the escape character itself.
_RESTORED_PATH = re.compile(rf'<{RESTORED_FILE_TAG} path="([^"]*)">')
_PATH_UNESCAPES = {"%25": "%", "%22": '"', "%3C": "<", "%EF%BC%9C": "＜"}
_PATH_ESCAPED = re.compile("|".join(re.escape(code) for code in _PATH_UNESCAPES))
_TASK_CHARS = 300
#: Who wrote what a fold restores: a file's text comes back as a read of it would, and the
#: plan and the agents' tasks are the agent's own words. Neither is the platform's.
_READ = ToolResultSource(tool_name="files_read_file")
_AGENT = ModelSource("agent")
_STATUS_WORDS = {"blocked": "waiting for input"}
_RUNNING_AGENTS_NOTE = (
    "Still working when the conversation was compacted. Each one's report arrives as a "
    "message when it finishes; `agents_list` shows where they stand now."
)


def _unescape_path(escaped: str) -> str:
    return _PATH_ESCAPED.sub(lambda found: _PATH_UNESCAPES[found[0]], escaped)


def _unescape_legacy_path(escaped: str) -> str:
    return escaped.replace("%22", '"')


@dataclass(frozen=True)
class Restored:
    """The parts to attach to the checkpoint, and what they hold for the divider."""

    parts: list[parts.Restored] = field(default_factory=list[parts.Restored])
    names: list[str] = field(default_factory=list)
    #: The running agents alone, for the fold's context-injection notice.
    agents: str | None = None


def recent_files(messages: Sequence[ModelMessage]) -> list[str]:
    """The paths ``messages`` read or wrote through the file tools, or restored at an
    earlier fold, newest first and each once, as the calls spelled them."""
    calls: dict[str, str] = {}
    touched: list[str] = []
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolCallPart) and part.tool_name in _FILE_TOOLS:
                path = part.args_as_dict().get("path")
                if isinstance(path, str):
                    calls[part.tool_call_id] = path
            elif isinstance(part, ToolReturnPart) and part.outcome == "success":
                if part.tool_call_id in calls:
                    touched.append(calls[part.tool_call_id])
            elif isinstance(part, parts.Restored) and part.topic == FILE_TOPIC and part.path:
                touched.append(part.path)
            elif isinstance(part, UserPromptPart) and isinstance(part.content, str):
                # A restore stored before restores were parts of their own.
                found: list[str] = _RESTORED_PATH.findall(part.content)
                # Restores framed before the current note header escaped only the quote.
                current = part.content.startswith(header(NOTE_TAG, ""))
                unescape = _unescape_path if current else _unescape_legacy_path
                # A restore lists its files newest first; ``touched`` runs oldest first.
                touched.extend(unescape(path) for path in reversed(found))
    return list(dict.fromkeys(reversed(touched)))


async def restore_after_fold(
    deps: RunDeps, settings: Settings, messages: Sequence[ModelMessage]
) -> Restored:
    """Re-read the files ``messages`` (the history being folded) last touched and the
    thread's live plan, within the settings' budgets."""
    names: list[str] = []
    hosts: set[str] = set()
    spent = 0.0
    per_file = int(settings.compaction_restore_file_tokens * CHARS_PER_TOKEN_PROSE)
    at = datetime.now(UTC).isoformat(timespec="minutes")
    restored: list[parts.Restored] = []
    for path in recent_files(messages):
        if len(names) >= settings.compaction_restore_files:
            break
        read = await read_again(deps, path, max_chars=per_file)
        if read is None or read.host in hosts:
            continue
        cost = chars_to_tokens(len(read.text))
        if spent + cost > settings.compaction_restore_total_tokens:
            break
        spent += cost
        hosts.add(read.host)
        names.append(read.path)
        restored.append(
            parts.restored(FILE_TOPIC, read.text, as_of=at, source=_READ, path=read.path)
        )
    plan = await _live_plan(deps)
    if plan is not None:
        names.append(PLAN_TOPIC)
        # The status rides on the frame, where the agent-written body cannot restate it.
        restored.append(
            parts.restored(
                PLAN_TOPIC, render_plan(plan), as_of=at, source=_AGENT, status=plan.status
            )
        )
    # Read last: the caller records the checkpoint with no await after this returns, so a
    # child that settles after this read settles after the checkpoint, and its report
    # lands behind it.
    agents = _render_agents(await _running_agents(deps))
    if agents is not None:
        # Each agent's task is the brief the agent wrote for it.
        restored.append(parts.restored(AGENTS_TOPIC, agents.text, as_of=at, source=_AGENT))
        names.extend(agents.names)
    return Restored(
        parts=restored, names=names, agents=None if agents is None else agents.text
    )


@dataclass(frozen=True)
class _AgentsBlock:
    text: str
    names: list[str]


async def _running_agents(deps: RunDeps) -> list[SubagentView]:
    launcher = deps.caps.get_optional(SubagentLauncher)
    if launcher is None or deps.conversation_id is None:
        return []
    try:
        return await launcher.working_children(deps.run.owner_id, deps.conversation_id)
    except Exception:  # a fold must not fail over its notice of running agents
        logger.warning("could not list running agents for a fold", exc_info=True)
        return []


def _render_agents(agents: list[SubagentView]) -> _AgentsBlock | None:
    if not agents:
        return None
    lines = [_RUNNING_AGENTS_NOTE]
    for agent in agents:
        callsign = f" ({agent.callsign})" if agent.callsign else ""
        status = _STATUS_WORDS.get(agent.status, "running")
        task = clip(" ".join(agent.task.split()), _TASK_CHARS)
        lines.append(f"- `{agent.handle}`{callsign} — {status}: {task}")
    return _AgentsBlock(
        text="\n".join(lines), names=[f"agent {agent.handle}" for agent in agents]
    )


async def _live_plan(deps: RunDeps) -> Plan | None:
    plans = deps.caps.get_optional(PlanMode)
    if plans is None or deps.conversation_id is None:
        return None
    plan = await plans.current(deps.run.owner_id, deps.conversation_id)
    if plan is None or plan.status not in _LIVE_PLAN:
        return None
    return plan
