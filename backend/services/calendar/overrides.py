"""What becomes of the dates changed on their own when their series is edited.

What a date still has in common with its series follows the series: a new title reaches the
dates that kept the old one, and a date that was never moved moves along. Which occurrence it
stands in for follows `cancellations.py`. The same rules hold for the store and for a server's
document (`ics_edit.py`), so the two stay equal.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence, Set
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from services.calendar.cancellations import counterparts
from services.calendar.limits import reading
from services.calendar.recurrence import cancelled_instants, parse_zone
from services.calendar.schedule import Scheduled, schedule_of, series_of, times_of
from services.calendar.views import EventView, Override

_NAMED_DATES = 5


class ChangedDatesLost(ValueError):
    """An edit has no place for some of the dates that were changed on their own: ``dates``, all
    of them, in order, as they are now."""

    def __init__(self, message: str, dates: tuple[Override, ...]) -> None:
        super().__init__(message)
        self.dates: tuple[Override, ...] = dates


@dataclass(frozen=True)
class Followed:
    """A changed date in the new series."""

    #: Its occurrence on the series' own clock, where an hour the clocks skip keeps its time.
    start: datetime
    override: Override
    moved_along: bool


def carry_overrides(
    before: EventView, after: EventView, *, drop: Collection[datetime] = ()
) -> tuple[Override, ...]:
    """The changed dates of ``before`` as those of ``after``, the edited event. ``drop`` are the
    original starts of those that may be lost.

    Raises:
        ChangedDatesLost: ``after`` has no place for some of the others.
        ValueError: They can't follow the new schedule.
    """
    overrides = [_with_texts(each, before, after) for each in before.overrides]
    if not overrides or schedule_of(before) == schedule_of(after):
        return tuple(overrides)
    cancelled = cancelled_instants(before.exdates)
    followed = follow_schedule(overrides, cancelled, before, after)
    refuse_loss(overrides, followed, cancelled, before, drop)
    return in_order(each.override for each in followed if each is not None)


@reading("a changed date")
def follow_schedule(
    overrides: Sequence[Override], cancelled: Set[datetime], old: Scheduled, new: Scheduled
) -> list[Followed | None]:
    """Each changed date of the series ``old`` once it is ``new``, or ``None`` for one whose
    occurrence is gone. Raises :class:`ValueError` when they can't follow.

    ``cancelled`` are the dates that don't show, whose changes never stand in the way.
    """
    before, after = series_of(old), series_of(new)
    if before is None:
        raise ValueError(
            "these are single dates of a series that isn't here, so change them one at a time"
        )
    ids = {each.original_start for each in overrides}
    known = counterparts(ids, before, before)
    if ids - known.keys() - cancelled:
        raise ValueError(
            "a date was changed that the series doesn't have, so delete that date first"
        )
    kept = counterparts(ids, before, after) if after is not None else {}
    found: list[Followed | None] = []
    for each in overrides:
        start = kept.get(each.original_start)
        moved = is_moved(each, old)
        if moved and start is not None and old.all_day != new.all_day:
            if each.original_start not in cancelled:
                raise ValueError(
                    "one date of the series has a time of its own, so delete that date first"
                )
            start = None
        found.append(None if start is None else _followed(each, start, old, new, moved))
    return found


def is_moved(override: Override, series: Scheduled) -> bool:
    """Whether a changed date begins at another time than its occurrence."""
    return override.starts_at != override.original_start or override.all_day != series.all_day


def refuse_loss(
    overrides: Sequence[Override],
    followed: Sequence[Followed | None],
    cancelled: Set[datetime],
    series: Scheduled,
    agreed: Collection[datetime],
) -> None:
    """Raise :class:`ChangedDatesLost` if a date that shows is among those left behind, unless
    each such date is ``agreed`` to go, by its original start."""
    lost = in_order(
        each
        for each, kept in zip(overrides, followed, strict=True)
        if kept is None and each.original_start not in cancelled
    )
    if {each.original_start for each in lost} <= set(agreed):
        return
    zone = UTC if series.all_day else parse_zone(series.timezone)
    local = [each.original_start.astimezone(zone) for each in lost]
    days = [f"{day:%b} {day.day}, {day.year}" for day in local]
    more = [f"{len(days) - _NAMED_DATES} more"] if len(days) > _NAMED_DATES else []
    raise ChangedDatesLost(
        "the new schedule has no place for dates that were changed on their own ("
        + "; ".join([*days[:_NAMED_DATES], *more])
        + "), so delete those dates first",
        lost,
    )


def in_order(overrides: Iterable[Override]) -> tuple[Override, ...]:
    return tuple(sorted(overrides, key=lambda each: each.original_start))


def plain(text: str | None) -> str:
    """A text as it compares: no text and an empty one are the same."""
    return (text or "").replace("\r\n", "\n").strip()


def _followed(
    override: Override, start: datetime, old: Scheduled, new: Scheduled, moved: bool
) -> Followed:
    original = start.astimezone(UTC)
    if moved:
        return Followed(start, replace(override, original_start=original), moved_along=False)
    length = override.ends_at - override.starts_at
    if length == old.ends_at - old.starts_at:
        length = new.ends_at - new.starts_at
    rezoned = times_of(old)[2:] != times_of(new)[2:]
    return Followed(
        start,
        replace(
            override,
            original_start=original,
            starts_at=original,
            ends_at=original + length,
            timezone=new.timezone if rezoned else override.timezone,
            all_day=new.all_day,
        ),
        moved_along=True,
    )


def _with_texts(override: Override, before: EventView, after: EventView) -> Override:
    def follow(own: str | None, old: str | None, new: str | None) -> str | None:
        return new if plain(own) == plain(old) else own

    return replace(
        override,
        title=follow(override.title, before.title, after.title) or override.title,
        description=follow(override.description, before.description, after.description),
        location=follow(override.location, before.location, after.location),
    )
