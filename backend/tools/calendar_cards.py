"""What an approval card says a calendar call will do. The operator alone reads it, so its times
are written as the calendar page writes them; the model gets ISO timestamps instead."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, tzinfo

from core.text import clip
from services.calendar import CalendarView, EventView, OccurrenceView
from services.calendar.occurrences import (
    dates_without_rule,
    lone_date,
    occurrence_at,
    original_start_of,
)
from services.calendar.recurrence import parse_zone
from services.calendar.rules import rule_parts
from services.calendar.schedule import Timed

_TITLE_CHARS = 80
_GUESTS_TOLD = "If other people are invited, the server may tell them."
# As `frontend/src/lib/format/time.ts` writes them.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "June", "July", "Aug", "Sept", "Oct", "Nov", "Dec")
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_UNITS = {"HOURLY": "hour", "DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}

type NamedDate = EventView | OccurrenceView


@dataclass(frozen=True)
class NewTimes:
    """When a new event will be, as it will be stored."""

    starts_at: datetime
    ends_at: datetime
    timezone: str
    all_day: bool


def date_at(event: EventView, shown_at: datetime) -> NamedDate:
    """The one date of a series that shows at a moment. Where none does, the call goes on to
    fail, and its card names the moment it was given. Raises :class:`ValueError` when two do."""
    original = original_start_of(event, shown_at)
    try:
        return occurrence_at(event, original)
    except ValueError:
        length = event.ends_at - event.starts_at
        return replace(event, starts_at=shown_at, ends_at=shown_at + length)


def addition(title: str, times: NewTimes, rrule: str | None, calendar: str | None) -> str:
    """The line for a new event. ``calendar`` names where it goes, if that needs saying."""
    what = _quoted(title) if calendar is None else f"{_quoted(title)} to {_quoted(calendar)}"
    if rrule is None:
        return f"Adds {what}, {when(times)}."
    return f"Adds {what}, a series that repeats{_every(rrule)}, starting {when(times)}."


def change(calendar: CalendarView, event: EventView, date: NamedDate | None) -> str:
    """The line for a change to an event, or to one ``date`` of it."""
    there = _is_on_server(calendar, event)
    line = f"Changes {_whole(event)}"
    if date is not None:
        line = f"Changes only the {when(date)} occurrence of {_quoted(date.title)}"
    if there:
        line += ", on the calendar's server too"
    if date is not None:
        line += "; the rest of the series stays"
    return f"{line}. {_GUESTS_TOLD}" if there else f"{line}."


def deletion(calendar: CalendarView, event: EventView, date: NamedDate | None) -> str:
    """The line for a deletion of an event, or of one ``date`` of it."""
    if date is not None:
        named = f"{when(date)} occurrence of {_quoted(date.title)}"
        line = f"Cancels the {named}; the rest of the series stays."
    elif event.rrule is not None:
        line = f"Deletes {_whole(event)}, a series starting {when(event)}."
    else:
        dates = dates_without_rule(event)
        alone = f", {when(dates[0])}" if len(dates) == 1 else ""
        line = f"Deletes {_whole(event)}{alone}."
    if _is_on_server(calendar, event):
        line += f" The copy on the calendar's server goes too. {_GUESTS_TOLD}"
    return line


def when(date: Timed) -> str:
    """``Tue, Jan 5 2027, 10:00 AM–11:00 AM (Europe/Madrid)``, on the event's own clock."""
    if date.all_day:
        first = date.starts_at.astimezone(UTC)
        # The stored end is the day after the last.
        last = date.ends_at.astimezone(UTC) - timedelta(days=1)
        return f"{_day(first)}{f' to {_day(last)}' if last > first else ''}, all day"
    zone: tzinfo
    try:
        zone = parse_zone(date.timezone)
    except ValueError:
        zone = UTC
    start, end = date.starts_at.astimezone(zone), date.ends_at.astimezone(zone)
    span = f"{_day(start)}, {_clock(start)}"
    if end.date() != start.date():
        span += f" to {_day(end)}, {_clock(end)}"
    elif end != start:
        span += f"–{_clock(end)}"
    return f"{span} ({zone})"


def _is_on_server(calendar: CalendarView, event: EventView) -> bool:
    return calendar.synced and event.may_be_on_server


def _day(moment: datetime) -> str:
    weekday, month = _WEEKDAYS[moment.weekday()], _MONTHS[moment.month - 1]
    return f"{weekday}, {month} {moment.day} {moment.year}"


def _clock(moment: datetime) -> str:
    return f"{moment.hour % 12 or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def _every(rrule: str) -> str:
    parts = rule_parts(rrule)
    unit, interval = _UNITS.get(parts.get("FREQ", "")), int(parts.get("INTERVAL", "1"))
    if unit is None:
        return ""
    return f" every {unit}" if interval == 1 else f" every {interval} {unit}s"


def _whole(event: EventView) -> str:
    if event.rrule is not None:
        return f"every occurrence of {_quoted(event.title)}"
    count = len(dates_without_rule(event))
    if count > 1:
        return f"all {count} dates of {_quoted(event.title)}"
    return _quoted((lone_date(event) or event).title)


def _quoted(title: str) -> str:
    """A title on one line in quotes, so it reads as the event's words, not the card's."""
    return f"“{clip(' '.join(title.split()), _TITLE_CHARS)}”"
