"""Putting what a document holds into a calendar, and a calendar into a document."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from models.calendar import UTC_TIMEZONE
from services.calendar.ics import ParsedEvent, export_ics, read_ics
from services.calendar.limits import LAST_YEAR
from services.calendar.overrides import in_order
from services.calendar.recurrence import cancelled_instants
from services.calendar.rules import canonical_rrule
from services.calendar.service import CalendarService
from services.calendar.views import EventView, ServerCopy

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ImportResult:
    """What an import did, per event — so the operator is told *"12 new, 3 updated"* rather
    than a bare success."""

    created: int = 0
    updated: int = 0
    skipped: int = 0


async def store_entry(
    service: CalendarService,
    owner_id: str,
    calendar_id: str,
    entry: ParsedEvent,
    existing: EventView | None,
    *,
    server: ServerCopy | None = None,
) -> EventView:
    """Create the event a document holds, or make ``existing`` say what the document does.

    ``server`` is where a document from the calendar's server is kept, and leaves the
    cancellations to `ServerCopy`. Raises :class:`ValueError` for an event the store rejects.
    """
    if existing is None:
        return await service.create_event(
            owner_id,
            calendar_id,
            title=entry.title,
            starts_at=entry.starts_at,
            ends_at=entry.ends_at,
            timezone=entry.timezone,
            all_day=entry.all_day,
            description=entry.description,
            location=entry.location,
            rrule=entry.rrule,
            exdates=entry.exdates,
            overrides=entry.overrides,
            uid=entry.uid,
            remote_href=server.href if server else None,
            remote_etag=server.etag if server else None,
        )
    return await service.update_event(
        owner_id,
        existing.id,
        title=entry.title,
        starts_at=entry.starts_at,
        ends_at=entry.ends_at,
        timezone=entry.timezone,
        all_day=entry.all_day,
        description=entry.description or "",
        location=entry.location or "",
        rrule=entry.rrule,
        clear_rrule=entry.rrule is None,
        exdates=None if server else entry.exdates,
        overrides=entry.overrides,
        server=server,
    )


async def complete_from(
    service: CalendarService, owner_id: str, event: EventView, entry: ParsedEvent
) -> EventView:
    """Store what was never recorded of the server's unchanged copy: which dates it cancels or
    changes, and its zone if that was stored as UTC for want of a known name. An event
    rescheduled here since has dates that can't be compared with the server's.

    Of a document that holds only some dates, just one may be stored, at the time it shows. Of one
    that has changed dates ahead of the series, one of those may be, in place of the series."""
    if not event.changed_dates_read and event.starts_at in entry.ahead_of_series:
        copy = ServerCopy(event.remote_href, event.remote_etag, entry.exdates)
        return await store_entry(service, owner_id, event.calendar_id, entry, event, server=copy)
    rule = canonical_rrule(entry.rrule) if entry.rrule else None
    one_of_them = _is_plain_date_of(event, entry)
    if not one_of_them:
        if (event.starts_at, event.all_day, event.rrule) != (entry.starts_at, entry.all_day, rule):
            return event
        misread = event.timezone == UTC_TIMEZONE != entry.timezone
        read = event.changed_dates_read and event.remote_exdates is not None
        if not misread and (read or event.timezone != entry.timezone):
            return event
    endless = event.ends_at.year > LAST_YEAR
    return await service.update_event(
        owner_id,
        event.id,
        starts_at=entry.starts_at if one_of_them else None,
        ends_at=entry.ends_at if one_of_them or endless else None,
        all_day=entry.all_day if one_of_them else None,
        timezone=entry.timezone,
        rrule=entry.rrule,
        overrides=entry.overrides,
        server=ServerCopy(event.remote_href, event.remote_etag, entry.exdates),
    )


async def import_into(
    service: CalendarService, owner_id: str, calendar_id: str, data: bytes | str
) -> ImportResult:
    """Merge an ICS document into a calendar, matching on ``UID``.

    Matching on the UID is what makes re-importing the same file **idempotent** — the
    second run updates the same rows instead of doubling the calendar. An entry the store
    rejects (an unparseable rule, an impossible zone) is counted as skipped, never allowed
    to abort the rest of the file.
    """
    # Checked up front rather than discovered per event: an import into a calendar that
    # doesn't exist is a bad request, not an empty result.
    _ = await service.get_calendar(owner_id, calendar_id)

    created = updated = 0
    read = read_ics(data)
    skipped = len(read.unread)
    for entry in read.events:
        try:
            existing = (
                await service.find_by_uid(owner_id, calendar_id, entry.uid) if entry.uid else None
            )
            joins = entry.loose_dates and existing and not _is_plain_date_of(existing, entry)
            if existing is not None and joins:
                await _add_dates(service, owner_id, existing, entry)
            else:
                _ = await store_entry(service, owner_id, calendar_id, entry, existing)
            if existing is None:
                created += 1
            else:
                updated += 1
        except ValueError:
            logger.warning("calendar: skipping an event the store rejected", exc_info=True)
            skipped += 1
    return ImportResult(created=created, updated=updated, skipped=skipped)


async def export_calendar(service: CalendarService, owner_id: str, calendar_id: str) -> bytes:
    """One calendar as an ICS document (its stored rules — not their expansions, which is
    the whole point of shipping a standard file rather than a list of dates)."""
    calendar = await service.get_calendar(owner_id, calendar_id)
    events = await service.list_events(owner_id, calendar_id)
    return export_ics(events, calendar_name=calendar.name, skip_unwritable=True)


def _is_plain_date_of(event: EventView, entry: ParsedEvent) -> bool:
    """Whether a stored event is one of the dates of a document that holds only some of a series,
    kept as an event of its own rather than as a changed date."""
    if event.rrule is not None or event.overrides:
        return False
    return any(
        event.all_day == date.all_day and event.starts_at in (date.starts_at, date.original_start)
        for date in entry.loose_dates
    )


async def _add_dates(
    service: CalendarService, owner_id: str, series: EventView, entry: ParsedEvent
) -> None:
    """Apply a file that holds only some dates of a series to the event stored for it here, whose
    other dates stay."""
    changed = {each.original_start: each for each in entry.loose_dates}
    overrides = {each.original_start: each for each in series.overrides} | changed
    others = [s for s in series.exdates if not cancelled_instants([s]) & changed.keys()]
    _ = await service.update_event(
        owner_id,
        series.id,
        exdates=[*others, *entry.exdates],
        overrides=in_order(overrides.values()),
    )
