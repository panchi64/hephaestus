"""One email can be cached several times, once for each folder and label it was listed under.
Its copies are found by the server's id for it, and share what was read and triaged."""

from __future__ import annotations

from sqlalchemy import ColumnElement, func
from sqlmodel import Session, col, select

from ..models import MailMessage

#: What reading and triaging an email leaves on its row.
_READING = (
    "body_enc",
    "reply_text_enc",
    "quoted_text_enc",
    "signature_enc",
    "summary_enc",
    "implied_events_enc",
    "urgency",
    "spam",
    "tags",
    "triaged_at",
)


def copies_of(session: Session, row: MailMessage) -> list[MailMessage]:
    """The same email under the account's other folders and labels."""
    if not row.server_id:
        return []
    same = select(MailMessage).where(
        MailMessage.account_id == row.account_id,
        MailMessage.server_id == row.server_id,
        MailMessage.id != row.id,
    )
    return list(session.exec(same).all())


def share_reading(copies: list[MailMessage], row: MailMessage) -> None:
    """Give a row what was already read and triaged on one of ``copies``, so that listing a
    label doesn't spend a model call on each email under it."""
    read = next((copy for copy in copies if copy.triaged_at is not None), None)
    if read is None:
        return
    for field in _READING:
        setattr(row, field, getattr(read, field))


def join_copies(session: Session, row: MailMessage) -> None:
    """Even out what was read and triaged between a row that just got its server id and the
    copies that turned out to have."""
    group = [row, *copies_of(session, row)]
    for member in group:
        if member.triaged_at is None:
            share_reading(group, member)
            session.add(member)


def one_per_email(*where: ColumnElement[bool]) -> ColumnElement[bool]:
    """Of the rows matching ``where``, one for each email."""
    email = func.coalesce(MailMessage.server_id, MailMessage.id)
    first = select(func.min(MailMessage.id)).where(*where).group_by(MailMessage.account_id, email)
    return col(MailMessage.id).in_(first)
