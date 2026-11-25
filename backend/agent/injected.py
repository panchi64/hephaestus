"""How a message that is not the operator's reaches the model.

A sub-agent's report is delivered into the launching thread the same way an operator's
mid-turn message is — queued in the inbox, handed over at the next model-request boundary.
That road is the right one and was chosen deliberately: the injection point amends the
*next, not-yet-sent* request, so nothing queued can interrupt a model that is mid-stream.

What it cannot do is let the two arrive looking the same, or the transcript would claim the
operator typed a report, the model would answer as though they had, and every later turn
would replay it that way. So each message becomes the part for who sent it, decided by its
``source``, never by looking at its text (``core/parts.py``).
"""

from __future__ import annotations

from pydantic_ai import UserPromptPart
from pydantic_ai.messages import ModelRequestPart

from core import parts
from runs import QueuedMessage
from runs.events.messages import MessageSource
from services.subagents.report import report_sender


def framed(
    text: str, source: MessageSource, *, sender: str | None = None, notice: str | None = None
) -> ModelRequestPart:
    """``text`` as the part for who sent it.

    The operator's own words are handed over untouched: they are what a user message is,
    and framing them would put the platform between the operator and the model. A plugin's
    post travels as the operator's (``sender`` names the plugin) and reaches the model as
    the plugin's words.
    """
    match source:
        case "operator":
            return UserPromptPart(text) if sender is None else parts.plugin_post(sender, text)
        case "subagent":
            return parts.subagent_report(report_sender(text) or "sub-agent", text)
        case "agent":
            return parts.agent_message(sender or "an agent", text)
        case "system":
            return parts.notice(notice or "notice", text)


def injected_part(message: QueuedMessage) -> ModelRequestPart:
    """One queued message as the model should read it."""
    return framed(message.text, message.source, sender=message.sender, notice=message.notice)
