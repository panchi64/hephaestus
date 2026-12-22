"""The calendar capability (`CAL-1..3`).

- ``service`` — calendars + events, and the window read that expands recurrences.
- ``recurrence`` — RFC 5545 ``RRULE`` expansion, done in the event's own time zone.
- ``cancellations`` — which occurrences stay cancelled when a series changes.
- ``ics`` — import/export of standard calendar files (`CAL-2`).
- ``zones`` — the IANA zone behind a document's own name for one.
- ``ics_document``/``ics_edit`` — changes to a server's own document that leave the rest alone.
- ``event_changes`` — the operator's edits, deletions and moves, on the server and here.
- ``remote``/``caldav_move`` — an event's copy on its server: rewriting it, and moving it.
- ``exclusive`` — one writer at a time per calendar.
- ``caldav`` — sync against a remote CalDAV collection (`CAL-2`).
- ``nl`` — natural-language event entry (`CAL-3`).
"""

from __future__ import annotations

from services.calendar.service import (
    CalendarService,
    CalendarView,
    EventView,
    OccurrenceView,
)

__all__ = ["CalendarService", "CalendarView", "EventView", "OccurrenceView"]
