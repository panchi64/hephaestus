"""``chat.post``: a window sending the agent a message, in a new chat or an existing one.

The message starts a turn, so the operator confirms each one (or always allows this
plugin's current version to post), and it reaches the agent as the plugin's request.
"""

from __future__ import annotations

from pydantic import JsonValue

from core.exceptions import NotFoundError
from core.workspace_envelope import PLUGIN_MESSAGE_TAG, envelope
from services.conversations import ConversationStore
from services.private_area import PrivateArea

from .base import BridgeCall, BridgeCapability, Confirmation
from .registry import BRIDGE

PROMPT_MAX_CHARS = 4000
_SUMMARY_CHARS = 120


def _prompt(call: BridgeCall) -> str:
    return call.text("prompt", max_chars=PROMPT_MAX_CHARS)


def _conversation(call: BridgeCall) -> str | None:
    return call.optional_text("conversation_id", max_chars=64)


async def _target(call: BridgeCall) -> str | None:
    """The chat to post in, None for a new one. A plugin never reaches the Private area,
    open or not, so a private chat answers exactly as a missing one does.

    Raises:
        NotFoundError: the chat is private.
    """
    conversation_id = _conversation(call)
    if conversation_id is not None and await call.services.get(PrivateArea).is_private(
        conversation_id
    ):
        raise NotFoundError("conversation not found")
    return conversation_id


async def _where(call: BridgeCall) -> str:
    conversation_id = await _target(call)
    if conversation_id is None:
        return "a new chat"
    titles = await call.services.get(ConversationStore).titles(
        [conversation_id], call.window.owner_id, include_private=False
    )
    title = titles.get(conversation_id)
    return f'the chat "{_clip(title)}"' if title else "an untitled chat"


def _clip(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= _SUMMARY_CHARS else flat[: _SUMMARY_CHARS - 1] + "…"


async def _asks(call: BridgeCall) -> Confirmation:
    prompt = _prompt(call)
    shown = _clip(prompt)
    return Confirmation(
        summary=f'send "{shown}" to {await _where(call)}',
        grant="chat.post",
        detail=prompt if shown != prompt else None,
    )


async def _post(call: BridgeCall) -> JsonValue:
    # The agent reads it as the plugin's request, which the operator let it make, never as
    # words the operator typed: "always allow" means nobody may have read this one.
    posted = envelope(
        PLUGIN_MESSAGE_TAG,
        f"the plugin {call.window.plugin} posted this, and the operator allowed it to.",
        _prompt(call),
    )
    conversation_id = await call.send_chat(posted, await _target(call))
    return {"conversation_id": conversation_id}


BRIDGE.register(BridgeCapability("chat.post", "chat.post", _post, asks=_asks))
