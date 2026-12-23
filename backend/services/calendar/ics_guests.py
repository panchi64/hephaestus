"""Who an event in a server's document is with, and what of it only that server can hold."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from services.calendar.ics import ParsedEvent, changes_later_dates, read_events, read_ics
from services.calendar.ics_document import (
    Document,
    EventLines,
    Line,
    as_document,
    param_value,
)
from services.calendar.recurrence import cancelled_instants
from services.calendar.views import EventView


def has_guests(document: str) -> bool:
    """Whether the event is with other people, whose copies a scheduling server keeps."""
    return any(event.named("ORGANIZER") or event.named("ATTENDEE") for event in _events(document))


def organized_by(document: Document | str, addresses: Iterable[str]) -> bool:
    """Whether the event has no organizer, or one who goes by one of these addresses."""
    mine = {_mailbox(address) for address in addresses} - {""}
    organizers = [line for event in _events(document) for line in event.named("ORGANIZER")]
    return all(mine & _organizer_addresses(line) for line in organizers)


def only_some_dates(document: str, uid: str) -> bool:
    """Whether the document holds several dates of a series without the series, as for a guest
    invited to only those."""
    same = [event for event in _events(document) if str(event.component.get("uid")) == uid]
    return len(same) > 1 and all(event.named("RECURRENCE-ID") for event in same)


def holds_more_dates(document: Document | str, event: EventView) -> bool:
    """Whether the document has a series where a single event is stored, or more dates than are
    stored, so that a change to the stored event would reach dates it doesn't show."""
    if event.rrule is not None and event.changed_dates_read:
        return False
    doc = as_document(document)
    lines = doc.events
    entries = [entry for entry in read_events(doc.components).events if entry.uid == event.uid]
    if event.rrule is not None:
        return any(entry.ahead_of_series for entry in entries)
    # From the lines, because a series whose rule can't be read is not among the entries. Some
    # apps write an empty rule for an event that has none.
    if any(
        not line.text.rstrip().endswith(":")
        for there in lines
        if str(there.component.get("uid")) == event.uid and not there.named("RECURRENCE-ID")
        for line in (*there.named("RRULE"), *there.named("RDATE"))
    ):
        return True
    shown: set[datetime] = set()
    for entry in entries:
        shown |= _dates_of(entry) - cancelled_instants(entry.exdates)
    return len(shown) > len(_dates_of(event) | cancelled_instants(event.exdates))


def _dates_of(event: ParsedEvent | EventView) -> set[datetime]:
    """The original starts of an event that has no rule."""
    return {event.starts_at, *(each.original_start for each in event.overrides)}


def only_a_server_holds(document: str) -> bool:
    """Whether the event has dates the store doesn't model: extra ones, or a change to every
    date from one on; or dates that can't be read."""
    unmodelled = any(
        event.named("RDATE") or event.named("EXRULE") or changes_later_dates(event.component)
        for event in _events(document)
    )
    return unmodelled or bool(read_ics(document).unread)


def _events(document: Document | str) -> list[EventLines]:
    return as_document(document).events


def _organizer_addresses(line: Line) -> set[str]:
    """The addresses an ``ORGANIZER`` goes by, and that of whoever acts for them."""
    _, params, value = line.parts
    named = (param_value(params, name) for name in ("EMAIL", "SENT-BY"))
    return {_mailbox(address) for address in (value, *named) if address}


def _mailbox(value: str) -> str:
    return value.strip().lower().removeprefix("mailto:")
