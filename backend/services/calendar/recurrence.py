"""Recurrence expansion — one stored rule, many occurrences, computed at read time.

A recurring event is a single row carrying an RFC 5545 ``RRULE`` (`models/calendar.py`).
Nothing is ever materialized: a caller asks "what falls inside this window" and this module
walks the rule (`rules.py`), filters the operator's ``EXDATE`` cancellations, and
returns UTC instants. That keeps an open-ended rule finite (the window bounds it), keeps an
edit to a series a single-row update, and keeps the DB free of thousands of rows nobody asked
for.

## Why the expansion runs in the event's own time zone

Expanding in UTC is the classic calendar bug: a daily 09:00 Madrid standup expanded as
"08:00 UTC + 24h" becomes 10:00 local the moment Spain moves to summer time. So a timed
event is expanded against a ``dtstart`` **localized to its own IANA zone**, and
``dateutil`` advances the *wall clock* (it re-attaches the same ``tzinfo`` to each generated
datetime), so 09:00 stays 09:00 and only the UTC instant shifts across the DST boundary.
Each occurrence is converted back to UTC exactly once, at the end.

An **all-day** event is the mirror image: it is a *date* range, so it is expanded in UTC and
never localized at all. Localizing it is what makes "the 9th" become the 8th at 23:00 for a
viewer one zone west — the shift `CAL-1` calls out. Its instants are UTC midnights and stay
that way, whoever reads them.

``UNTIL`` is normalized before the rule is parsed: ``dateutil`` refuses to mix a floating or
date-only ``UNTIL`` with an aware ``dtstart``, and both forms are legal in a file the
operator imported, so they are rewritten into the UTC form the parser accepts.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.serde import as_utc
from services.calendar.limits import reading
from services.calendar.rules import parse_rule

# The ceiling on how many occurrences one expansion may return, for an absurd window.
MAX_OCCURRENCES = 1000

# Twice the longest IANA name. `ZoneInfo` takes a name for a path, and fails on a long one.
_MAX_ZONE_CHARS = 64


def parse_zone(name: str | None) -> ZoneInfo:
    """The event's IANA zone. Raises :class:`ValueError` on an unknown name so the route
    can answer 422 rather than silently pretending the event is in UTC — a wrong zone is a
    wrong time, which is worse than a rejected write."""
    if not name:
        return ZoneInfo("UTC")
    if len(name) > _MAX_ZONE_CHARS:
        raise ValueError(f"unknown time zone {name[:_MAX_ZONE_CHARS]!r}…")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(f"unknown time zone {name!r}") from exc


@reading("an event's dates")
def expand(
    *,
    starts_at: datetime,
    ends_at: datetime,
    timezone: str,
    all_day: bool,
    rrule: str | None,
    exdates: Sequence[str] = (),
    window_start: datetime,
    window_end: datetime,
    limit: int = MAX_OCCURRENCES,
) -> list[tuple[datetime, datetime]]:
    """The occurrences of one event that overlap ``[window_start, window_end)``, as UTC
    ``(start, end)`` pairs in chronological order.

    Overlap, not containment: an event that began before the window but is still running
    inside it belongs on the window's view of the calendar. ``exdates`` are the RFC 5545
    cancellations, matched against the occurrence's UTC start. Raises :class:`ValueError` for an
    event whose dates can't be worked out.
    """
    start = as_utc(starts_at)
    end = as_utc(ends_at)
    lo = as_utc(window_start)
    hi = as_utc(window_end)
    # A zero/negative span would make every overlap test false; treat it as a point in
    # time with no duration rather than dropping the event from the calendar entirely.
    duration = max(end - start, timedelta(0))

    cancelled = cancelled_instants(exdates)
    if not rrule:
        shows = start not in cancelled and start < hi and end >= lo
        return [(start, end)] if shows else []

    # All-day series live on the calendar grid, so they are expanded in UTC and never
    # localized; a timed series is expanded on its own wall clock (see the module docstring).
    zone = ZoneInfo("UTC") if all_day else parse_zone(timezone)
    rule = parse_rule(rrule, start.astimezone(zone), all_day=all_day)
    # `between` is start-keyed, so widen the left edge by the duration — an occurrence that
    # started before the window can still be running inside it.
    occurrences: list[tuple[datetime, datetime]] = []
    since = lo - duration if lo - start > duration else start
    for moment in rule.between(since, hi):
        occ_start = moment.astimezone(UTC)
        if occ_start in cancelled:
            continue
        occ_end = occ_start + duration
        if occ_start < hi and occ_end >= lo:
            occurrences.append((occ_start, occ_end))
        if len(occurrences) >= limit:
            break
    return occurrences


def next_occurrence(
    *,
    starts_at: datetime,
    ends_at: datetime,
    timezone: str,
    all_day: bool,
    rrule: str | None,
    exdates: Sequence[str] = (),
    after: datetime,
    horizon_days: int = 366,
) -> tuple[datetime, datetime] | None:
    """The first occurrence starting at or after ``after``, or ``None`` within
    ``horizon_days``. A bounded window rather than an open-ended walk, so a rule whose next
    hit is decades out (or never) can't spin."""
    moment = as_utc(after)
    found = expand(
        starts_at=starts_at,
        ends_at=ends_at,
        timezone=timezone,
        all_day=all_day,
        rrule=rrule,
        exdates=exdates,
        window_start=moment,
        window_end=moment + timedelta(days=horizon_days),
    )
    return next(((s, e) for s, e in found if s >= moment), None)


def cancelled_instants(exdates: Iterable[str]) -> set[datetime]:
    """The ``EXDATE`` set as UTC instants. An unparseable entry is skipped rather than
    failing the read — a corrupt cancellation should cost the operator one stray
    occurrence, not their whole calendar."""
    cancelled: set[datetime] = set()
    for raw in exdates:
        try:
            cancelled.add(as_utc(datetime.fromisoformat(raw)))
        except TypeError, ValueError, OverflowError:
            continue
    return cancelled
