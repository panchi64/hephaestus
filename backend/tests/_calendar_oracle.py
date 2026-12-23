"""What a calendar document shows, worked out from the document alone.

Uses icalendar to read it and dateutil to repeat wall-clock times without a zone, and none of
`services/calendar`, so the two can be compared.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, tzinfo

from dateutil.rrule import rrulestr
from icalendar import Calendar, Event
from icalendar.prop import vDDDLists, vDDDTypes, vRecur

from services.shapes import as_list

type Shown = tuple[datetime, datetime, str]


def shown_in(document: str | bytes, start: datetime, end: datetime) -> list[Shown]:
    """The start, end and title of every date in ``document`` that begins in the window."""
    series: list[Event] = []
    changed: list[Event] = []
    for event in Calendar.from_ical(document).walk("VEVENT"):
        assert isinstance(event, Event)
        (series if event.get("recurrence-id") is None else changed).append(event)

    found: list[Shown] = []
    replaced = {(str(e.get("uid")), _utc(_value(e, "recurrence-id"))) for e in changed}
    cancelled: set[tuple[str, datetime]] = set()
    for event in series:
        uid, title = str(event.get("uid")), str(event.get("summary"))
        cancelled |= {(uid, _utc(moment)) for moment in _exdates(event)}
        for begins in _repeated(event, end):
            if (uid, begins) not in replaced | cancelled:
                found.append((begins, begins + _length(event), title))
    for event in changed:
        if (str(event.get("uid")), _utc(_value(event, "recurrence-id"))) not in cancelled:
            begins = _utc(_value(event, "dtstart"))
            found.append((begins, begins + _length(event), str(event.get("summary"))))
    return sorted(each for each in found if start <= each[0] < end)


def _repeated(event: Event, until: datetime) -> list[datetime]:
    first = _value(event, "dtstart")
    rule: object = event.get("rrule")
    if rule is None:
        return [_utc(first)]
    assert isinstance(rule, vRecur)
    zone: tzinfo | None = first.tzinfo if isinstance(first, datetime) else UTC
    clock = first if isinstance(first, datetime) else datetime.combine(first, time.min)
    repeated = rrulestr(rule.to_ical().decode(), dtstart=clock.replace(tzinfo=None))
    last = until.replace(tzinfo=None) + timedelta(days=2)
    walls = repeated.between(clock.replace(tzinfo=None), last, inc=True)
    return [wall.replace(tzinfo=zone).astimezone(UTC) for wall in walls]


def _length(event: Event) -> timedelta:
    if event.get("duration") is not None:
        duration: object = event.get("duration")
        assert isinstance(duration, vDDDTypes) and isinstance(duration.dt, timedelta)
        return duration.dt
    return _utc(_value(event, "dtend")) - _utc(_value(event, "dtstart"))


def _exdates(event: Event) -> list[date]:
    held: object = event.get("exdate")
    groups = [group for group in as_list(held) or [held] if isinstance(group, vDDDLists)]
    moments = [value.dt for group in groups for value in group.dts]
    return [moment for moment in moments if isinstance(moment, date)]


def _value(event: Event, name: str) -> date:
    held: object = event.get(name)
    assert isinstance(held, vDDDTypes) and isinstance(held.dt, date)
    return held.dt


def _utc(moment: date) -> datetime:
    if isinstance(moment, datetime):
        return moment.astimezone(UTC)
    return datetime.combine(moment, time.min, tzinfo=UTC)
