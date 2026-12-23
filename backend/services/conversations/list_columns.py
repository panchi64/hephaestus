"""What the thread list shows of a thread that isn't in memory: how many messages it has stored,
and how its newest one starts. Its row keeps both (``message_count``, ``last_preview_enc``)."""

from __future__ import annotations

from typing import NamedTuple

from cryptography.exceptions import InvalidTag
from sqlalchemy import func
from sqlmodel import Session, col, select

from core.vault import Vault
from models.conversation import Conversation, Message

PREVIEW_CHARS = 140


class StoredMessages(NamedTuple):
    """A thread's stored messages, on every branch and with its checkpoints: how many there
    are, and the sealed text of the newest."""

    total: int
    newest_text_enc: str | None


def read_messages(session: Session, conversation_ids: list[str]) -> dict[str, StoredMessages]:
    """The stored messages of each thread, read from the message rows in two queries."""
    if not conversation_ids:
        return {}
    counts = dict(
        session.exec(
            select(Message.conversation_id, func.count())
            .where(col(Message.conversation_id).in_(conversation_ids))
            .group_by(Message.conversation_id)
        ).all()
    )
    newest = (
        select(Message.conversation_id, func.max(Message.seq).label("seq"))
        .where(col(Message.conversation_id).in_(conversation_ids))
        .group_by(Message.conversation_id)
        .subquery()
    )
    texts = dict(
        session.exec(
            select(Message.conversation_id, Message.text).join(
                newest,
                (col(Message.conversation_id) == newest.c.conversation_id)
                & (Message.seq == newest.c.seq),
            )
        ).all()
    )
    return {cid: StoredMessages(counts.get(cid, 0), texts.get(cid)) for cid in conversation_ids}


def open_preview(vault: Vault, text_enc: str | None) -> str | None:
    """The preview in a sealed text, or None when it is blank."""
    text = vault.decrypt_str(text_enc).strip() if text_enc else ""
    return clip_preview(text)


def preview_if_readable(vault: Vault, text_enc: str | None) -> str | None:
    """:func:`open_preview`, or None for a text that can't be opened."""
    try:
        return open_preview(vault, text_enc)
    except InvalidTag, ValueError:
        return None


def clip_preview(text: str) -> str | None:
    """A preview's worth of ``text``. Clipping it again gives the same thing."""
    return text[:PREVIEW_CHARS].rstrip() or None


def fill_list_columns(session: Session, vault: Vault, conversation: Conversation) -> None:
    """Bring the row's columns up to its message rows, those written in this transaction
    included. A newest text that can't be opened leaves the row unfilled."""
    stored = read_messages(session, [conversation.id])[conversation.id]
    try:
        preview = open_preview(vault, stored.newest_text_enc)
    except InvalidTag, ValueError:
        conversation.message_count = conversation.last_preview_enc = None
        return
    conversation.message_count = stored.total
    conversation.last_preview_enc = None if preview is None else vault.encrypt_str(preview)
