"""The moments a calendar document writes, and which date of a series one of them names.

RFC 5545 wants a ``RECURRENCE-ID`` and an ``EXDATE`` in the form of the series' ``DTSTART``.
Some apps write another, which often names one date all the same. It is read so where only one
of the series' dates fits. Where several do, it is a :class:`ValueError`, because a wrong guess
would show one date twice and hide another.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, time, timedelta
from functools import cached_property

from icalendar import Event as IEvent
from icalendar.prop import vDDDTypes

from core.serde import as_utc
from services.calendar.cancellations import Series
from services.calendar.limits import calendar_instant, require_year
from services.calendar.recurrence import parse_zone
from services.calendar.schedule import Scheduled, series_of

_DAY = timedelta(days=1)
# The clock of the zone furthest ahead of UTC shows midnight at this hour of the day before.
_EARLIEST_NEXT_MIDNIGHT = 10
_UNCLEAR = "it can't be told which date of the series is meant"


def moment_of(prop: object) -> date | datetime:
    """The date or date-time a ``DTSTART``/``DTEND``/``RECURRENCE-ID`` value carries. Raises
    :class:`ValueError` for anything else, or a moment the calendar can't hold."""
    if not isinstance(prop, vDDDTypes) or not isinstance(prop.dt, date):
        raise ValueError("expected a date or date-time property")
    if isinstance(prop.dt, datetime):
        _ = calendar_instant(prop.dt)
    return require_year(prop.dt)


def instant_from(value: date | datetime, all_day: bool) -> datetime:
    """A ``DATE`` becomes UTC midnight; a floating ``DATE-TIME`` (no zone at all) is read
    as UTC, matching how the store treats a naive timestamp everywhere else."""
    if all_day:
        return datetime.combine(value, time.min, tzinfo=UTC)
    if not isinstance(value, datetime):
        raise ValueError("a non-all-day instant must be a datetime")
    return calendar_instant(value)


class OriginalStarts:
    """Which occurrence of a series a changed or cancelled date is. Held for the whole series, so
    that its rule is walked once however many such dates it has.

    ``master`` is the series' own ``VEVENT``, for the dates it has beside its rule.
    """

    def __init__(self, series: Scheduled | None, master: IEvent | None = None) -> None:
        self._series: Scheduled | None = series
        self._has_extra: bool = master is not None and master.get("rdate") is not None
        self._known: set[datetime] = set()
        self._on_days: Counter[date] = Counter()
        self._reached: datetime | None = None

    def named_by(self, prop: object) -> datetime:
        """The original start of the date that a ``RECURRENCE-ID`` or one value of an ``EXDATE``
        names. Raises :class:`ValueError` when that can't be told."""
        named, series = moment_of(prop), self._series
        if not isinstance(named, datetime):
            by_day = series is None or series.all_day
            return instant_from(named, all_day=True) if by_day else self._on(named)
        exact = as_utc(named)
        if series is None:
            return exact
        if series.all_day:
            days = [named.date()]
            if named.utcoffset() == timedelta(0) and named.hour >= _EARLIEST_NEXT_MIDNIGHT:
                days.append(named.date() + _DAY)
            return self._only(instant_from(day, all_day=True) for day in days)
        zone = parse_zone(series.timezone)
        if named.tzinfo is None:
            return self._only([exact, named.replace(tzinfo=zone).astimezone(UTC)])
        if named.time() != time.min or self._has_extra or self._happens(exact):
            return exact
        days = {named.date(), exact.astimezone(zone).date()}
        fitting = {at for at in map(self._on, days) if self._happens(at)}
        return self._only(fitting) if fitting else exact

    def _only(self, readings: Iterable[datetime]) -> datetime:
        found = set(readings)
        if len(found) > 1:
            found = {at for at in found if self._happens(at)}
        if len(found) != 1:
            raise ValueError(_UNCLEAR)
        return found.pop()

    def _on(self, day: date) -> datetime:
        """The occurrence on a day, by the series' own time of day. Raises :class:`ValueError`
        when the series has several that day."""
        assert self._series is not None
        zone = parse_zone(self._series.timezone)
        clock = self._series.starts_at.astimezone(zone).time()
        found = datetime.combine(day, clock, tzinfo=zone).astimezone(UTC)
        if self._repeated is not None and not self._repeated.once_a_day:
            _ = self._happens(found + _DAY)
            if self._on_days[day] > 1:
                raise ValueError(_UNCLEAR)
        return found

    def _happens(self, moment: datetime) -> bool:
        # A day past it, because a clock change can put starts slightly out of order.
        while self._reached is None or self._reached <= moment + _DAY:
            start = next(self._starts, None)
            if start is None:
                break
            self._reached = start.astimezone(UTC)
            self._known.add(self._reached)
            self._on_days[start.date()] += 1
        return moment in self._known

    @cached_property
    def _repeated(self) -> Series | None:
        return series_of(self._series) if self._series is not None else None

    @cached_property
    def _starts(self) -> Iterator[datetime]:
        if self._repeated is not None:
            return self._repeated.starts()
        return iter([self._series.starts_at] if self._series is not None else ())
