"""The interchange format (`CAL-2`): ICS documents to events, and events to documents.

Nothing here talks to the DB, so the same parser serves the ICS upload route
(`ics_files.py`) *and* the CalDAV sync (a CalDAV object **is** an ICS document — see
`caldav.py`).

**Round-trip is lossless for the fields we model.** Everything the store keeps —
``uid``/``summary``/``description``/``location``, the span, the zone, all-day-ness, the
``RRULE``, the ``EXDATE`` set, and the dates changed on their own (``RECURRENCE-ID``) —
survives an export→import cycle unchanged. That falls out of writing timed events with a
``TZID`` parameter (so the zone name comes back, not just the instant) and all-day events as
``DATE`` values (so they stay dates and can't be re-read as midnight-in-some-zone).

Properties we don't model — attendees, alarms, attachments, extra dates (``RDATE``) — are
**dropped on import rather than half-kept**. A half-parsed attendee list is worse than none:
it would look authoritative on screen and be wrong.

## Changed dates that need a decision

- A date that is both changed and cancelled stays cancelled. A changed date whose ``STATUS``
  is ``CANCELLED`` is a cancellation.
- One that changes every later date too (``RANGE=THISANDFUTURE``) changes only its own here.
  It is reported as not fully read, and its series isn't rescheduled on the server.
- Dates whose series isn't in the document, as for a guest invited to only some, make one event
  that shows exactly those dates.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta

from icalendar import Calendar as ICalendar
from icalendar import Event as IEvent
from icalendar.prop import vDDDLists, vDDDTypes, vRecur, vText

from core.serde import as_utc
from models.calendar import DEFAULT_TIMEZONE, UTC_TIMEZONE
from services.calendar.overrides import in_order
from services.calendar.recurrence import cancelled_instants, parse_zone
from services.calendar.schedule import Timed, normalize_span
from services.calendar.views import EventView, Override
from services.calendar.zones import forget_names, named_zone
from services.shapes import as_list

logger = logging.getLogger(__name__)

PRODID = "-//Hephaestus//Calendar//EN"
ICS_MEDIA_TYPE = "text/calendar"
_UNTITLED = "(untitled)"


@dataclass(frozen=True)
class ParsedEvent:
    """One event, in the store's own vocabulary — the shape ``create_event`` takes, so an
    importer is a loop and not a translation layer."""

    uid: str | None
    title: str
    starts_at: datetime
    ends_at: datetime
    timezone: str = DEFAULT_TIMEZONE
    all_day: bool = False
    description: str | None = None
    location: str | None = None
    rrule: str | None = None
    exdates: list[str] = field(default_factory=list)
    overrides: tuple[Override, ...] = ()
    #: Every date in the document, when it holds dates of a series without the series.
    loose_dates: tuple[Override, ...] = ()


# --- export ---------------------------------------------------------------


def export_ics(events: Sequence[EventView], *, calendar_name: str | None = None) -> bytes:
    """Serialize events as one ``VCALENDAR`` document.

    A timed event is written in its **own** zone with a ``TZID`` parameter rather than as a
    UTC stamp: the instant alone would round-trip, but the zone — the thing a recurrence has
    to be expanded in — would be lost, and the series would start drifting at the next DST
    boundary in whatever tool read the file.
    """
    document = ICalendar()
    document.add("prodid", PRODID)
    document.add("version", "2.0")
    document.add("calscale", "GREGORIAN")
    if calendar_name:
        # The de-facto name property; every consumer that shows a calendar name reads it.
        document.add("x-wr-calname", calendar_name)

    for event in events:
        for component in _components(event):
            document.add_component(component)
    return document.to_ical()


def _components(event: EventView) -> Iterator[IEvent]:
    cancelled = cancelled_instants(event.exdates)
    replaced = cancelled | {each.original_start for each in event.overrides}
    if event.rrule or event.starts_at not in replaced:
        yield _series_component(event)
    for override in event.overrides:
        if override.original_start in cancelled:
            continue
        component = _component(event, override)
        component.add("recurrence-id", _moment_in(event, override.original_start))
        yield component


def _component(event: EventView, content: EventView | Override) -> IEvent:
    component = IEvent()
    component.add("uid", event.uid)
    component.add("summary", content.title)
    component.add("dtstamp", event.updated_at)
    if content.description:
        component.add("description", content.description)
    if content.location:
        component.add("location", content.location)
    # DTEND is exclusive, which is what the store already holds.
    end = _moment_in(content, content.ends_at)
    if isinstance(end, datetime) and end.fold:
        # A zone's clock names only the first pass of an hour that it repeats.
        end = content.ends_at
    component.add("dtstart", _moment_in(content, content.starts_at))
    component.add("dtend", end)
    return component


def _series_component(event: EventView) -> IEvent:
    component = _component(event, event)
    if event.rrule:
        component.add("rrule", vRecur.from_ical(event.rrule))
    if event.exdates:
        cancelled = [as_utc(datetime.fromisoformat(stamp)) for stamp in event.exdates]
        component.add("exdate", [_moment_in(event, moment) for moment in cancelled])
    return component


def _moment_in(event: Timed, moment: datetime) -> date | datetime:
    """A moment as the event writes its own: a ``DATE``, so the day stays a day, or a time on
    its zone's clock."""
    return moment.date() if event.all_day else moment.astimezone(parse_zone(event.timezone))


# --- import ---------------------------------------------------------------


def read_components(data: bytes | str) -> list[IEvent]:
    """Every ``VEVENT`` in document order. Raises :class:`ValueError` when it isn't ICS."""
    forget_names()
    try:
        document = ICalendar.from_ical(data)
    except ValueError as exc:
        raise ValueError(f"not a readable calendar file: {exc}") from exc
    return [event for event in document.walk("VEVENT") if isinstance(event, IEvent)]


@dataclass(frozen=True)
class ReadIcs:
    """What a document holds: the events that could be read, and for each ``VEVENT`` that
    couldn't, or not fully, its ``UID``, or ``None`` when it has none."""

    events: list[ParsedEvent]
    unread: list[str | None]


def parse_ics(data: bytes | str) -> list[ParsedEvent]:
    """The events of `read_ics` alone."""
    return read_ics(data).events


def read_ics(data: bytes | str) -> ReadIcs:
    """Every event in an ICS document, normalized, a series together with its changed dates.

    A component that can't be understood at all (no start, unparseable dates) is **set
    aside with a log line** rather than failing the import — one malformed entry in a
    thousand-event file the operator didn't write shouldn't cost them the other 999.
    """
    # An override shares its series' UID, so read alone it would be stored over the series.
    events: list[IEvent] = []
    dates: dict[str, list[IEvent]] = {}
    for component in read_components(data):
        if component.get("recurrence-id") is not None and component.get("uid"):
            dates.setdefault(str(component.get("uid")), []).append(component)
        else:
            events.append(component)

    parsed: list[ParsedEvent] = []
    unread: list[str | None] = []
    with_series: set[str] = set()
    for component in events:
        uid = str(component.get("uid")) if component.get("uid") else None
        if uid is not None:
            with_series.add(uid)
        try:
            event = parse_event(component)
        except ValueError, TypeError, AttributeError:
            logger.warning("calendar: skipping an unreadable VEVENT during import", exc_info=True)
            unread.append(uid)
            continue
        changed, stamps = _read_dates(dates.get(uid, []) if uid else [], event, unread)
        known = cancelled_instants(event.exdates)
        more = [stamp for stamp in stamps if not cancelled_instants([stamp]) <= known]
        parsed.append(replace(event, overrides=changed, exdates=[*event.exdates, *more]))
    for uid, components in dates.items():
        if uid in with_series:
            continue
        changed, stamps = _read_dates(components, None, unread)
        if changed:
            parsed.append(_loose(uid, changed, stamps))
    return ReadIcs(parsed, unread)


def _read_dates(
    components: Sequence[IEvent], series: ParsedEvent | None, unread: list[str | None]
) -> tuple[tuple[Override, ...], list[str]]:
    """The changed dates of a series, and those its document cancels one by one. What can't be
    read whole is added to ``unread``."""
    found: dict[datetime, tuple[int, bool, Override]] = {}
    for component in components:
        try:
            override = read_override(component, series)
        except ValueError, TypeError, AttributeError:
            logger.warning("calendar: skipping an unreadable changed date", exc_info=True)
            unread.append(str(component.get("uid")))
            continue
        if changes_later_dates(component):
            unread.append(str(component.get("uid")))
        revision = _sequence(component)
        known = found.get(override.original_start)
        if known is None or known[0] <= revision:
            found[override.original_start] = revision, is_cancelled(component), override
    stamps = [at.isoformat() for at in sorted(found) if found[at][1]]
    # Without a series, dates that are all cancelled still say which ones they are.
    every = series is None and len(stamps) == len(found)
    kept = (override for _, cancelled, override in found.values() if every or not cancelled)
    return in_order(kept), stamps


def _loose(uid: str, dates: tuple[Override, ...], cancelled: list[str]) -> ParsedEvent:
    """Dates whose series isn't in the document as one event. A single one is an ordinary event.
    Of several, the event stands on the first date, which its own change replaces."""
    first = dates[0]
    several = len(dates) > 1
    starts_at = first.original_start if several else first.starts_at
    return ParsedEvent(
        uid=uid,
        title=first.title,
        starts_at=starts_at,
        ends_at=starts_at + (first.ends_at - first.starts_at),
        timezone=first.timezone,
        all_day=first.all_day,
        description=first.description,
        location=first.location,
        exdates=cancelled,
        overrides=dates if several else (),
        loose_dates=dates,
    )


def read_override(component: IEvent, series: ParsedEvent | None) -> Override:
    """One changed date. Raises as `parse_event` does."""
    own = parse_event(component)
    starts_at, ends_at, zone = normalize_span(own.starts_at, own.ends_at, own.timezone, own.all_day)
    untitled = component.get("summary") is None and series is not None
    return Override(
        original_start=_original_start(component, series),
        title=series.title if untitled and series else own.title,
        description=own.description,
        location=own.location,
        starts_at=starts_at,
        ends_at=ends_at,
        timezone=zone,
        all_day=own.all_day,
    )


def _original_start(component: IEvent, series: ParsedEvent | None) -> datetime:
    """The occurrence a ``RECURRENCE-ID`` names. Its type may differ from the series' start: a
    date then names the timed occurrence of that day, and a time the day it is on."""
    moment = moment_of(component.get("recurrence-id"))
    if isinstance(moment, datetime):
        if series is not None and series.all_day:
            return _instant(moment.date(), all_day=True)
        return as_utc(moment)
    if series is None or series.all_day:
        return _instant(moment, all_day=True)
    zone = parse_zone(series.timezone)
    clock = series.starts_at.astimezone(zone).time()
    return datetime.combine(moment, clock, tzinfo=zone).astimezone(UTC)


def is_cancelled(component: IEvent) -> bool:
    return str(component.get("status") or "").strip().upper() == "CANCELLED"


def changes_later_dates(component: IEvent) -> bool:
    named: object = component.get("recurrence-id")
    return isinstance(named, vDDDTypes) and "RANGE" in named.params


def _sequence(component: IEvent) -> int:
    text = str(component.get("sequence") or 0)
    return int(text) if text.isdecimal() else 0


def moment_of(prop: object) -> date | datetime:
    """The date or date-time a ``DTSTART``/``DTEND``/``EXDATE`` value carries."""
    if not isinstance(prop, vDDDTypes) or not isinstance(prop.dt, date):
        raise TypeError("expected a date or date-time property")
    return prop.dt


def parse_event(component: IEvent) -> ParsedEvent:
    """One ``VEVENT``. Raises ``ValueError`` or ``TypeError`` for one that can't be read."""
    start_prop = component.get("dtstart")
    if start_prop is None:
        raise ValueError("VEVENT has no DTSTART")
    raw_start = moment_of(start_prop)
    all_day = not isinstance(raw_start, datetime)

    zone_name = _zone_name(start_prop, raw_start)
    start = _instant(raw_start, all_day)
    end = _end_instant(component, start, all_day)

    rrule = component.get("rrule")
    if rrule is not None and not isinstance(rrule, vRecur | vText):
        raise TypeError("unsupported RRULE")
    return ParsedEvent(
        uid=str(component.get("uid")) if component.get("uid") else None,
        title=_text(component.get("summary")) or _UNTITLED,
        starts_at=start,
        ends_at=end,
        timezone=zone_name,
        all_day=all_day,
        description=_text(component.get("description")),
        location=_text(component.get("location")),
        rrule=rrule.to_ical().decode() if rrule is not None else None,
        exdates=exdate_stamps(component, all_day),
    )


def _zone_name(start_prop: object, raw_start: date | datetime) -> str:
    """The event's IANA zone, which a recurrence is expanded in. All-day events are
    date-based and are always stored in UTC. In a zone with no IANA name, the instant is kept
    and the event falls back to UTC, rather than being lost."""
    if not isinstance(raw_start, datetime):
        return UTC_TIMEZONE
    zone = named_zone(start_prop, raw_start)
    if zone is not None:
        return zone.key
    tzid = start_prop.params.get("TZID") if isinstance(start_prop, vDDDTypes) else None
    if tzid:
        logger.warning("calendar: unknown TZID %r on import; falling back to UTC", tzid)
    return UTC_TIMEZONE


def _instant(value: date | datetime, all_day: bool) -> datetime:
    """A ``DATE`` becomes UTC midnight; a floating ``DATE-TIME`` (no zone at all) is read
    as UTC, matching how the store treats a naive timestamp everywhere else."""
    if all_day:
        return datetime.combine(value, time.min, tzinfo=UTC)
    if not isinstance(value, datetime):
        raise TypeError("a non-all-day instant must be a datetime")
    return as_utc(value)


def _end_instant(component: IEvent, start: datetime, all_day: bool) -> datetime:
    """``DTEND`` when present, else ``DTSTART + DURATION``, else the RFC 5545 default: a
    whole day for a ``DATE`` event, a zero-length instant for a timed one."""
    end_prop = component.get("dtend")
    if end_prop is not None:
        return _instant(moment_of(end_prop), all_day)
    duration = component.get("duration")
    if isinstance(duration, vDDDTypes) and isinstance(duration.dt, timedelta):
        return start + duration.dt
    return start + timedelta(days=1) if all_day else start


def exdate_stamps(component: IEvent, all_day: bool) -> list[str]:
    """The ``EXDATE`` set as ISO UTC strings. The property may appear more than once and
    each occurrence may carry a list, so both shapes are flattened."""
    raw = component.get("exdate")
    if raw is None:
        return []
    groups = as_list(raw)
    if groups is None:
        groups = [raw]
    stamps: list[str] = []
    for group in groups:
        if not isinstance(group, vDDDLists):
            continue
        for value in group.dts:
            # RFC 5545 wants the type of DTSTART. A PERIOD, or a DATE on a timed series, is
            # dropped on its own rather than costing the whole event.
            if isinstance(value.dt, datetime) or (all_day and isinstance(value.dt, date)):
                stamps.append(_instant(value.dt, all_day).isoformat())
    return stamps


def _text(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None
