"""Queued-message events: everything waiting in a conversation's inbox (``runs/inbox.py``)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from .base import Body

#: Also the delivery order. A plugin's post travels as ``operator`` with the plugin as
#: sender. ``agent/injected.py`` picks the model's part by this, never by reading the text.
MessageSource = Literal["operator", "subagent", "agent", "system"]


class MessageQueued(Body):
    """A message entered the inbox. ``text`` is inline so replay can rebuild its row."""

    type: Literal["message.queued"] = "message.queued"
    message_id: str
    text: str
    source: MessageSource = "operator"
    #: The sending agent's handle.
    sender: str | None = None
    #: Carries attachments, file refs or a command, so it opens its own turn.
    turn: bool = False
    #: A ``system`` message's notice kind (``open-tasks``).
    notice: str | None = None


class MessageEdited(Body):
    """The operator rewrote a queued message; ``text`` is the full replacement."""

    type: Literal["message.edited"] = "message.edited"
    message_id: str
    text: str


class MessageWithdrawn(Body):
    """The operator withdrew a queued message before the run consumed it."""

    type: Literal["message.withdrawn"] = "message.withdrawn"
    message_id: str


class MessageHeld(Body):
    """A queued message was held from the drain (so it isn't injected mid-edit) or released.
    It keeps its place; the state is the backend's so every client sees it."""

    type: Literal["message.held"] = "message.held"
    message_id: str
    held: bool


class InboxWaiting(Body):
    """``waiting`` means the operator stopped the turn and the inbox holds until they send."""

    type: Literal["inbox.waiting"] = "inbox.waiting"
    waiting: bool


class MessageInjected(Body):
    """A queued message was handed to the model, in drain order, and is now part of the turn."""

    type: Literal["message.injected"] = "message.injected"
    message_id: str
    #: These repeat the queue frame's, which a client may lack (no live run, or scrolled out
    #: of the replay window).
    source: MessageSource = "operator"
    text: str = ""
    sender: str | None = None
    notice: str | None = None
    queued_at: datetime | None = None
    #: The turn opened on this message, so it is already the thread's prompt row.
    opens_turn: bool = False
