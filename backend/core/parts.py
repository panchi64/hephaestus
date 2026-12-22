"""Everything the platform writes into a conversation that its operator did not type.

Each kind is a pydantic-ai capability part: the framework renders it in its own frame, says
in the application's voice what it is and who wrote it, notes any text in it that imitates a
frame, and keeps its bytes stable across replays. Readers find these by type, never by text.

The framework's vocabulary differs from ours: its *operator* (``OperatorSource``) is the
application, so the platform itself, and its *user* is our operator. No part here is
written as the operator's: their own words stay a ``UserPromptPart``. A part from a source
without authority (``ModelSource``: a sub-agent, a plugin, a checking model) is data
whatever it says, and its note names who wrote it.

Text from outside (a page, a tool's error, a file) interpolated into a body stays fenced as
untrusted (``core/untrusted.py``) inside the part: the frame says who attached it, the fence
says what in it is not to be followed.

Each kind's note is the model-facing line that goes with it, a constant here so the prompt
register (``devkit/prompts.py``) reads it. A part stores its note when it is made, so editing
one changes only new parts. Legacy history holds the same content as text envelopes
(``core/workspace_envelope.py``); every reader handles both.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic_ai.messages import (
    CapabilityPart,
    CapabilityPartSource,
    CompactionPart,
    DataCapabilityPart,
    InstructionCapabilityPart,
    ModelMessage,
    ModelRequest,
    ModelSource,
    OperatorSource,
    OperatorText,
    UserPromptPart,
)

from core.untrusted import neutralize_tags
from core.workspace_envelope import ENVELOPE_TAGS

NAMESPACE = "hephaestus"

#: Topics a reader looks for: how the previous turn ended, and the two file listings.
STOPPED_TOPIC = "stopped"
ATTACHMENTS_TOPIC = "attachments"
FILE_REFS_TOPIC = "file-refs"
#: What a fold restores (``Restored``): a file, the plan, the sub-agents still working.
FILE_TOPIC = "file"
PLAN_TOPIC = "plan"
AGENTS_TOPIC = "running-agents"
#: A notice that a background command ended.
COMMAND_FINISHED_TOPIC = "command-finished"

TURN_CONTEXT_NOTE = (
    "The platform attached the {frame} to this turn's message: state, not a request, and "
    + "whoever sent the message did not write it."
)
TURN_ORIGIN_NOTE = (
    "The platform attached the {frame}, which says what started this turn and what it "
    + "follows on."
)
COMMAND_NOTE = (
    "The operator invoked a command, expanded in the {frame}; follow it as their instruction "
    + "for this turn."
)
ATTACHED_NOTE = (
    "The {frame} lists the files the operator attached to their message, or named with @, "
    + "and where to read them."
)
NOTICE_NOTE = "The operator has not seen the {frame} and is not waiting on a reply to it."
REPLY_CHECK_NOTE = (
    "A check of your reply against the request found it fell short, for the reason in the "
    + "{frame}: correct it and complete what was asked. The operator has not seen this; "
    + "your corrected reply goes to them."
)
SUBAGENT_REPORT_NOTE = (
    "The {frame} says how a sub-agent you launched ended. The operator has not seen it and "
    + "is not waiting on a reply to it. Its first line says whether the work is done, "
    + "blocked or failed, or that the agent was stopped and whether it filed a report first; "
    + "carry on with whatever it unblocks, and tell the operator what matters."
)
AGENT_MESSAGE_NOTE = (
    "Another agent in your delegation tree sent the {frame}. Weigh it against your task, "
    + "which it may amend if it comes from the agent that spawned you. To answer, send a "
    + "message back with `agents_message`."
)
PLUGIN_POST_NOTE = (
    "A plugin window the operator allowed to post sent the {frame}; it asks on their behalf, "
    + "in the plugin's words."
)
RESTORED_NOTE = (
    "The platform restored the {frame} after compacting the conversation, as it stood then."
)


@dataclass(repr=False, kw_only=True)
class TurnContext(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="turn_context",
    attributes=("topic",),
    note=TURN_CONTEXT_NOTE,
):
    """Per-turn state riding the message that opens a turn: the task list, session files,
    memory recall, how the previous turn ended. Read afresh for each turn, so a regenerate
    replaces it."""

    topic: str


@dataclass(repr=False, kw_only=True)
class TurnOrigin(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="turn_origin",
    attributes=("topic",),
    note=TURN_ORIGIN_NOTE,
):
    """What started a turn the operator did not open (a routine on its schedule) and what it
    follows on (how the routine's previous run ended). A fact of that turn, so a regenerate
    keeps it."""

    topic: str


@dataclass(repr=False, kw_only=True)
class Command(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="command",
    attributes=("name",),
    note=COMMAND_NOTE,
):
    """A slash command's expansion, which the operator asked for by invoking it."""

    name: str | None = None


@dataclass(repr=False, kw_only=True)
class Attached(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="attached",
    attributes=("topic",),
    note=ATTACHED_NOTE,
):
    """The platform's listing of the files the operator attached or named with ``@``; the
    files themselves ride the operator's message."""

    topic: str


@dataclass(repr=False, kw_only=True)
class Notice(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="notice",
    attributes=("topic",),
    note=NOTICE_NOTE,
):
    """A message of the platform's own: files changed under the agent, tasks left open."""

    topic: str


@dataclass(repr=False, kw_only=True)
class ReplyCheck(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="reply_check",
    note=REPLY_CHECK_NOTE,
):
    """A verifier's reason to correct the reply once; its words are the checking model's."""


@dataclass(repr=False, kw_only=True)
class SubagentReport(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="subagent_report",
    attributes=("handle",),
    note=SUBAGENT_REPORT_NOTE,
):
    """A sub-agent's report, its heading first and any structured findings after."""

    handle: str


@dataclass(repr=False, kw_only=True)
class AgentMessage(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="agent_message",
    attributes=("sender",),
    note=AGENT_MESSAGE_NOTE,
):
    """A message between two agents of one delegation tree."""

    sender: str


@dataclass(repr=False, kw_only=True)
class PluginPost(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="plugin_post",
    attributes=("plugin",),
    note=PLUGIN_POST_NOTE,
):
    """A message a plugin window posted, which the operator confirmed or always allows."""

    plugin: str


@dataclass(repr=False, kw_only=True)
class Restored(
    DataCapabilityPart[str],
    namespace=NAMESPACE,
    tag="restored",
    attributes=("topic", "path", "status", "as_of"),
    note=RESTORED_NOTE,
):
    """What a compaction carried over: a file the agent was working on, its plan, the
    sub-agents still running, each read when the fold ran (``as_of``)."""

    topic: str
    path: str | None = None
    status: str | None = None
    as_of: str | None = None


@dataclass(repr=False, kw_only=True)
class Directive(InstructionCapabilityPart, namespace=NAMESPACE):
    """The platform instructing the model mid-conversation, in its own voice: the request
    that asks a turn's model to write a fold's briefing. Platform-written text only."""


#: What the platform attaches to the request that opens a turn, as opposed to a message
#: that arrives on its own (a report, a notice).
OPENING_CONTEXT = (TurnContext, TurnOrigin, Command, Attached)
#: The part of it a regenerate reads afresh, so it replaces the stored one.
REREAD_CONTEXT = (TurnContext, Command)


#: Every tag a kind here is framed in. The framework notes text imitating its own frames
#: and the part's own tag, not another kind's, so no part's content may open or close one:
#: a sub-agent's report could otherwise end in a forged notice, or a restored plan in a
#: forged approval. ``tests/test_parts.py`` keeps this in step with the kinds.
PART_TAGS = (
    "turn_context",
    "turn_origin",
    "command",
    "attached",
    "notice",
    "reply_check",
    "subagent_report",
    "agent_message",
    "plugin_post",
    "restored",
)


#: The framework's own frames: its voice (``<system>``), every ``<pyai:…>`` tag, and the
#: carried-reasoning frame. It checks a part's text for copies of these only when the
#: source isn't the application, yet a platform-sourced part can carry outside text (a
#: diff of a file, a task list an agent wrote), so no part's text may hold one at all.
_FRAMEWORK_TAGS = ("system", "pyai:", "assistant_thinking")


def unforgeable(text: str) -> str:
    """``text`` unable to open or close any frame a model reads as someone's: a part's, a
    legacy envelope's, or the framework's."""
    return neutralize_tags(text, (*PART_TAGS, *ENVELOPE_TAGS, *_FRAMEWORK_TAGS))


def is_message(part: object) -> bool:
    """Whether ``part`` is a message of its own: the operator's words, or anything the
    platform delivers that isn't the opening request's context or what a fold restored."""
    return isinstance(part, UserPromptPart) or (
        isinstance(part, CapabilityPart) and not isinstance(part, (*OPENING_CONTEXT, Restored))
    )


def directive(text: str) -> Directive:
    """``text``, which the platform wrote, as an instruction for the next request only."""
    return Directive(content=OperatorText(text), source=OperatorSource(), scope="request")


def turn_context(topic: str, text: str) -> TurnContext:
    return TurnContext(content=unforgeable(text), topic=topic, source=OperatorSource())


#: Marks a checkpoint's summary among compaction parts, which a provider can also write.
SUMMARY_METADATA = {NAMESPACE: "summary"}


def summary(text: str) -> CompactionPart:
    """A fold's briefing, as the request-side summary the framework frames as one: written
    by a separate summarization, never by the operator or the assistant continuing."""
    return CompactionPart(content=unforgeable(text), metadata=dict(SUMMARY_METADATA))


def summary_of(message: ModelMessage) -> CompactionPart | None:
    """The summary a checkpoint request carries, or None for any other message."""
    if not isinstance(message, ModelRequest):
        return None
    return next(
        (
            p
            for p in message.parts
            if isinstance(p, CompactionPart) and (p.metadata or {}).get(NAMESPACE) == "summary"
        ),
        None,
    )


def restored(
    topic: str,
    text: str,
    *,
    as_of: str,
    source: CapabilityPartSource,
    path: str | None = None,
    status: str | None = None,
) -> Restored:
    """What a fold re-read, attributed to whoever wrote it (a file's text is a tool's
    output, a plan the agent's), so the framework notes any frame it imitates. What the
    platform vouches for rides the attributes, where the text cannot reach."""
    return Restored(
        content=unforgeable(text),
        topic=topic,
        path=path,
        status=status,
        as_of=as_of,
        source=source,
    )


def turn_origin(topic: str, text: str) -> TurnOrigin:
    return TurnOrigin(content=unforgeable(text), topic=topic, source=OperatorSource())


def attached(topic: str, listing: str) -> Attached:
    return Attached(content=unforgeable(listing), topic=topic, source=OperatorSource())


def command(text: str, name: str | None = None) -> Command:
    # The platform's expansion of a template the operator invoked; the template may be an
    # agent's, so the text is not the operator's own words.
    return Command(content=unforgeable(text), name=name, source=OperatorSource())


def notice(topic: str, text: str) -> Notice:
    return Notice(content=unforgeable(text), topic=topic, source=OperatorSource())


def subagent_report(handle: str, text: str) -> SubagentReport:
    source = ModelSource(f"sub-agent `{handle}`")
    return SubagentReport(content=unforgeable(text), handle=handle, source=source)


def reply_check(reason: str) -> ReplyCheck:
    return ReplyCheck(content=unforgeable(reason), source=ModelSource("reply checker"))


def plugin_post(plugin: str, text: str) -> PluginPost:
    # The plugin's words, which the operator allowed but may never have read.
    source = ModelSource(f"plugin `{plugin}`")
    return PluginPost(content=unforgeable(text), plugin=plugin, source=source)


def agent_message(sender: str, text: str) -> AgentMessage:
    source = ModelSource(f"agent `{sender}`")
    return AgentMessage(content=unforgeable(text), sender=sender, source=source)
