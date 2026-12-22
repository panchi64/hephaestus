"""The calendar capability (`CAL-1..3`).

- ``service`` — calendars + events, and the window read that expands recurrences.
- ``views`` — what the service hands out; ``override_rows`` — the rows of changed dates.
- ``recurrence`` — RFC 5545 ``RRULE`` expansion, done in the event's own time zone.
- ``occurrences`` — the dates an event shows, those changed on their own included.
- ``schedule`` — when an event happens, normalized and compared.
- ``limits``/``rules`` — the moments the calendar can hold, and the recurrence rules it can walk;
  the rest is refused where it comes in.
- ``edits`` — an event as an edit would leave it.
- ``cancellations``/``overrides`` — which occurrences stay cancelled, and what becomes of the
  dates changed on their own, when a series changes.
- ``ics``/``ics_files`` — standard calendar documents, and their import/export (`CAL-2`).
- ``ics_moments`` — the moments a document writes, and the date a ``RECURRENCE-ID`` names.
- ``zones`` — the IANA zone behind a document's own name for one.
- ``ics_document``/``ics_lines``/``ics_edit``/``ics_dates`` — changes to a server's own document
  that leave the rest alone: to its lines, to an event, and to one date of a series.
- ``ics_guests`` — who a server's event is with.
- ``event_changes`` — the operator's edits, deletions and moves, on the server and here.
- ``remote``/``caldav_move``/``uploads`` — an event's copy on its server: rewriting it, moving
  it, and putting it there.
- ``exclusive`` — one writer at a time per calendar.
- ``caldav`` — sync against a remote CalDAV collection (`CAL-2`).
- ``nl`` — natural-language event entry (`CAL-3`).
"""

from __future__ import annotations

from services.calendar.service import CalendarService
from services.calendar.views import CalendarView, EventView, OccurrenceView

__all__ = ["CalendarService", "CalendarView", "EventView", "OccurrenceView"]
