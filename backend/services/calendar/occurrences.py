"""The dates an event shows: its rule expanded, with the dates changed on their own in place of
the occurrences they stand in for, wherever they were moved to.

A date is named by the start its occurrence has by the rule (``original_start``), which stays
the same when the date is moved.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from core.serde import as_utc
from models.calendar import UTC_TIMEZONE
from services.calendar.limits import calendar_instant, reading
from services.calendar.recurrence import (
    cancelled_instants,
    expand,
    next_occurrence,
    parse_zone,
)
from services.calendar.schedule import normalize_span
from services.calendar.views import DateEdit, EventView, OccurrenceView, Override

_INSTANT = timedelta(seconds=1)


def occurrences_of(event: EventView, start: datetime, end: datetime) -> list[OccurrenceView]:
    """Every date of the event that overlaps ``[start, end)``, in no particular order."""
    recurring = _recurs(event)
    found = [
        _occurrence(event, _by_rule(event, *span), recurring)
        for span in expand(
            starts_at=event.starts_at,
            ends_at=event.ends_at,
            timezone=event.timezone,
            all_day=event.all_day,
            rrule=event.rrule,
            exdates=_not_by_rule(event),
            window_start=start,
            window_end=end,
        )
    ]
    lo, hi = as_utc(start), as_utc(end)
    found += [
        _occurrence(event, each, recurring, changed=True)
        for each in _shown_overrides(event)
        if each.starts_at < hi and each.ends_at >= lo
    ]
    return found


def next_of(event: EventView, after: datetime, *, horizon_days: int) -> OccurrenceView | None:
    """The event's first date that starts at or after ``after``, within ``horizon_days``."""
    span = next_occurrence(
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        timezone=event.timezone,
        all_day=event.all_day,
        rrule=event.rrule,
        exdates=_not_by_rule(event),
        after=after,
        horizon_days=horizon_days,
    )
    moment = as_utc(after)
    until = moment + timedelta(days=horizon_days)
    recurring = _recurs(event)
    found = [
        _occurrence(event, each, recurring, changed=True)
        for each in _shown_overrides(event)
        if moment <= each.starts_at < until
    ]
    if span is not None:
        found.append(_occurrence(event, _by_rule(event, *span), recurring))
    return min(found, key=lambda date: date.starts_at, default=None)


def original_start_of(event: EventView, shown_at: datetime) -> datetime:
    """Which date shows at a moment, by its original start: the moment itself when none does.

    Raises :class:`ValueError` when two dates do, one having been moved onto another.
    """
    moment = calendar_instant(shown_at)
    there = [
        date.original_start
        for date in occurrences_of(event, moment, moment + _INSTANT)
        if date.starts_at == moment
    ]
    if len(there) > 1:
        raise ValueError(
            "two dates of this series start at that time, because one was moved there, so this "
            + "one has to be changed or deleted on the calendar page"
        )
    return there[0] if there else moment


def dates_without_rule(event: EventView) -> list[Override]:
    """Every date that shows of an event that repeats by no rule: usually its own alone, but it
    can hold several dates of a series that isn't here."""
    replaced = cancelled_instants(event.exdates) | {o.original_start for o in event.overrides}
    dates = _shown_overrides(event)
    if event.starts_at not in replaced:
        dates.append(_by_rule(event, event.starts_at, event.ends_at))
    return dates


def lone_date(event: EventView) -> Override | None:
    """The only date of an event that holds one date of a series that isn't here. To the
    operator it is an event like any other, whose times are this date's."""
    if event.rrule is not None or not event.overrides:
        return None
    dates = dates_without_rule(event)
    return dates[0] if len(dates) == 1 else None


def require_another_date(event: EventView, gone: datetime) -> None:
    """Raise :class:`ValueError` unless the event shows a date besides ``gone``."""
    if event.rrule is not None:
        return
    if not event.overrides:
        raise ValueError("event does not recur; delete it instead")
    if all(date.original_start == gone for date in dates_without_rule(event)):
        raise ValueError("that is the event's last date, so delete the event instead")


def date_of(event: EventView, original_start: datetime) -> Override:
    """One date of a series as it is now, changed on its own or not. Raises
    :class:`ValueError` when the series has no such date."""
    if not event.rrule and not event.overrides:
        raise ValueError("the event doesn't repeat, so change the event itself")
    original = calendar_instant(original_start)
    if original in cancelled_instants(event.exdates):
        raise ValueError("that date was deleted from the series")
    changed = next((o for o in event.overrides if o.original_start == original), None)
    if changed is not None:
        return changed
    for date in occurrences_of(event, original, original + _INSTANT):
        if date.original_start == original:
            return _by_rule(event, date.starts_at, date.ends_at)
    raise ValueError("the series has no date at that time")


def occurrence_at(event: EventView, original_start: datetime) -> OccurrenceView:
    """`date_of` as an occurrence."""
    date = date_of(event, original_start)
    return _occurrence(event, date, _recurs(event), changed=date in event.overrides)


def changed_dates(event: EventView) -> list[datetime]:
    """The original start of each date that was changed on its own and still shows."""
    return [each.original_start for each in _shown_overrides(event)]


@reading("the date")
def edited_date(date: Override, edit: DateEdit) -> Override:
    """A date as an edit would leave it. A new start without an end keeps the length. Raises
    :class:`ValueError` for an edit that can't be stored."""
    title = edit.get("title")
    if title is not None and not title.strip():
        raise ValueError("event title must not be empty")
    switched = edit.get("all_day")
    all_day = date.all_day if switched is None else switched
    starts_at = edit.get("starts_at")
    if starts_at is None and all_day != date.all_day:
        if not all_day:
            raise ValueError("a date that is no longer all day needs a start time")
        # The day it is on where it happens, not the one it is on in UTC.
        starts_at = date.starts_at.astimezone(parse_zone(date.timezone)).replace(tzinfo=UTC)
    begins = calendar_instant(starts_at) if starts_at is not None else date.starts_at
    kept = begins + (date.ends_at - date.starts_at) if all_day == date.all_day else None
    zone = edit.get("timezone") or date.timezone
    begins, ends, zone = normalize_span(begins, edit.get("ends_at") or kept, zone, all_day)
    if begins.astimezone(parse_zone(zone)).fold:
        # A document can't name the second pass of an hour that a zone's clock repeats.
        zone = UTC_TIMEZONE
    description, location = edit.get("description"), edit.get("location")
    return Override(
        original_start=date.original_start,
        title=date.title if title is None else title.strip(),
        description=date.description if description is None else description or None,
        location=date.location if location is None else location or None,
        starts_at=begins,
        ends_at=ends,
        timezone=zone,
        all_day=all_day,
    )


def _shown_overrides(event: EventView) -> list[Override]:
    cancelled = cancelled_instants(event.exdates)
    return [each for each in event.overrides if each.original_start not in cancelled]


def _not_by_rule(event: EventView) -> list[str]:
    """The occurrences that don't show at their own time: cancelled, or changed."""
    return [*event.exdates, *(each.original_start.isoformat() for each in event.overrides)]


def _by_rule(event: EventView, start: datetime, end: datetime) -> Override:
    return Override(
        original_start=start,
        title=event.title,
        description=event.description,
        location=event.location,
        starts_at=start,
        ends_at=end,
        timezone=event.timezone,
        all_day=event.all_day,
    )


def _recurs(event: EventView) -> bool:
    return event.rrule is not None or len(dates_without_rule(event)) > 1


def _occurrence(
    event: EventView, date: Override, recurring: bool, *, changed: bool = False
) -> OccurrenceView:
    return OccurrenceView(
        occurrence_id=f"{event.id}@{date.original_start.isoformat()}",
        event_id=event.id,
        calendar_id=event.calendar_id,
        title=date.title,
        description=date.description,
        location=date.location,
        starts_at=date.starts_at,
        ends_at=date.ends_at,
        timezone=date.timezone,
        all_day=date.all_day,
        recurring=recurring,
        rrule=event.rrule,
        original_start=date.original_start,
        changed=changed,
    )
