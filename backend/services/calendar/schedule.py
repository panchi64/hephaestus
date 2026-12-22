"""When an event happens: its start, end, zone, all-day and rule, which only mean something
together. Pure, and shared by the store, the importers and the changes to a server's document.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Protocol

from core.serde import as_utc
from models.calendar import DEFAULT_TIMEZONE, UTC_TIMEZONE
from services.calendar.cancellations import Series
from services.calendar.recurrence import canonical_rrule, expand, parse_zone


class Timed(Protocol):
    @property
    def starts_at(self) -> datetime: ...
    @property
    def ends_at(self) -> datetime: ...
    @property
    def timezone(self) -> str: ...
    @property
    def all_day(self) -> bool: ...


class Scheduled(Timed, Protocol):
    @property
    def rrule(self) -> str | None: ...


def times_of(event: Timed) -> tuple[object, ...]:
    return event.starts_at, event.ends_at, event.timezone, event.all_day


def schedule_of(event: Scheduled) -> tuple[object, ...]:
    """When an event happens, in a form that can be compared."""
    return *times_of(event), canonical_rrule(event.rrule) if event.rrule else None


def series_of(event: Scheduled) -> Series | None:
    """The event as a series, or ``None`` when it doesn't repeat."""
    if not event.rrule:
        return None
    return Series(
        as_utc(event.starts_at), event.timezone, event.all_day, canonical_rrule(event.rrule)
    )


def normalize_span(
    starts_at: datetime,
    ends_at: datetime | None,
    timezone: str,
    all_day: bool,
) -> tuple[datetime, datetime, str]:
    """The stored ``(start, end, zone)`` for a submitted span.

    All-day is where the care goes: the dates are floored to **UTC** midnight with an
    exclusive end (the RFC 5545 ``DATE`` convention), never localized, so the day an event
    lands on is the same day for every reader. A timed event keeps its instants and only has
    its zone validated. A missing or inverted end becomes a one-hour (or one-day) span
    rather than an error — the operator meant an event, not a paradox.
    """
    zone_name = UTC_TIMEZONE if all_day else (timezone or DEFAULT_TIMEZONE)
    _ = parse_zone(zone_name)  # validate — raises ValueError on an unknown IANA name
    start = as_utc(starts_at)
    end = as_utc(ends_at) if ends_at is not None else None

    if all_day:
        start = start.replace(hour=0, minute=0, second=0, microsecond=0)
        end = (
            end.replace(hour=0, minute=0, second=0, microsecond=0)
            if end is not None
            else start + timedelta(days=1)
        )
        if end <= start:
            end = start + timedelta(days=1)
        return start, end, zone_name

    if end is None or end < start:
        end = start + timedelta(hours=1)
    return start, end, zone_name


def validated_rrule(
    rrule: str | None,
    start: datetime,
    end: datetime,
    timezone: str,
    all_day: bool,
) -> str | None:
    """Normalize and parse-check a recurrence rule at **write** time. A rule that can't
    expand is rejected where the operator can still fix it, rather than silently producing
    an empty calendar on every later read."""
    if not rrule or not rrule.strip():
        return None
    rule = canonical_rrule(rrule)
    # Expanding over a zero-width window exercises the parser without walking the series.
    _ = expand(
        starts_at=start,
        ends_at=end,
        timezone=timezone,
        all_day=all_day,
        rrule=rule,
        window_start=start,
        window_end=start,
    )
    return rule
