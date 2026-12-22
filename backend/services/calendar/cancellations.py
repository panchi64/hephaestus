"""Which occurrences of a series stay cancelled when the series, or the server's copy of it,
changes.

An occurrence of the changed series is cancelled exactly when the old occurrence it stands for
was. Which one it stands for:

- **The occurrence on the same date**, when the old and new series share dates: the new one
  begins on a date of the old, or the reverse. Starting a weekday series on Wednesday instead
  of Monday leaves every later date where it was.
- **The occurrence with the same number** otherwise: Mondays become Tuesdays, and the second
  Monday is now the second Tuesday. A start pushed past midnight by less than half a day, or
  read on another zone's clock, counts as this too.

A series that can repeat within a day is matched by its wall-clock times instead of its dates.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cached_property
from itertools import islice, takewhile
from zoneinfo import ZoneInfo

from core.serde import as_utc
from services.calendar.recurrence import cancelled_instants, parse_rule, parse_zone

# How far into a series its occurrences are matched: 270 years of a daily one. It bounds a
# rule that repeats every second.
_MAX_WALK = 100_000
_NUDGE = timedelta(hours=12)
_DAY = timedelta(days=1)

type _Key = Callable[[datetime], date]


@dataclass(frozen=True)
class Series:
    """A recurring event's timing: when it first happens, the clock it repeats on, the rule."""

    at: datetime
    timezone: str
    all_day: bool
    rrule: str

    @cached_property
    def zone(self) -> ZoneInfo:
        """The zone the series is expanded in: UTC for all-day dates."""
        return ZoneInfo("UTC") if self.all_day else parse_zone(self.timezone)

    @cached_property
    def parts(self) -> dict[str, str]:
        pairs = (part.partition("=") for part in self.rrule.upper().split(";"))
        return {name: value for name, _, value in pairs}

    @property
    def once_a_day(self) -> bool:
        """Whether no two occurrences can share a date."""
        return self.parts.get("FREQ") in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") and not (
            self.parts.keys() & {"BYHOUR", "BYMINUTE", "BYSECOND"}
        )

    @property
    def shape(self) -> dict[str, object]:
        """What two rules must agree on for their nth occurrences to match: `BYDAY=MO` and
        `BYDAY=TU` do, `BYDAY=MO` and `BYDAY=TU,TH` don't."""
        counted = {
            name: value.count(",")
            for name, value in self.parts.items()
            if name not in ("FREQ", "INTERVAL", "COUNT", "UNTIL", "WKST")
        }
        return {
            **counted,
            "FREQ": self.parts.get("FREQ"),
            "INTERVAL": self.parts.get("INTERVAL", "1"),
        }

    def starts(self) -> Iterator[datetime]:
        """Every occurrence's start on the series' own clock, cancelled ones included."""
        dtstart = as_utc(self.at).astimezone(self.zone)
        return islice(iter(parse_rule(self.rrule, dtstart, all_day=self.all_day)), _MAX_WALK)


def carry_cancellations(exdates: Sequence[str], old: Series, new: Series) -> list[str]:
    """The cancellations of ``old`` as cancellations of ``new``, by the module's rule.

    One whose occurrence has no counterpart is dropped: it would suppress an unrelated date
    after a later change.
    """
    cancelled = cancelled_instants(exdates)
    if old == new or not cancelled:
        return list(exdates)
    first_old, first_new = next(old.starts(), None), next(new.starts(), None)
    if first_old is None or first_new is None:
        return []

    last = max(cancelled)
    # A day past the last one, because a clock change can put starts slightly out of order.
    reached = takewhile(lambda start: _utc(start) - _DAY <= last, old.starts())
    gone = {number: start for number, start in enumerate(reached) if _utc(start) in cancelled}
    if not gone:
        return []

    key = _date if old.once_a_day and new.once_a_day else _wall
    if _numbers_match(old, new, first_old, first_new, key):
        kept = (s for number, s in enumerate(islice(new.starts(), max(gone) + 1)) if number in gone)
    else:
        keys = {key(start) for start in gone.values()}
        until = max(keys)
        kept = (s for s in takewhile(lambda s: key(s) <= until, new.starts()) if key(s) in keys)
    return [_utc(start).isoformat() for start in kept]


def merge_server_cancellations(
    local: Sequence[str],
    known: Sequence[str] | None,
    server: Sequence[str],
    old: Series | None,
    new: Series,
) -> list[str]:
    """The cancellations of a synced series once the server's copy has changed.

    The server's list decides every date it has ever carried, so one it dropped comes back. A
    cancellation it never had was made only here, and stays.

    Args:
        local: The dates cancelled here, for the series as stored.
        known: Those the server had at the last sync, or ``None`` when that was not recorded,
            in which case all of ``local`` counts as made here.
        server: The server's dates now.
        old: The series as stored, or ``None`` when the event didn't recur.
        new: The server's series.
    """
    shared = cancelled_instants(known or ())
    only_here = [stamp for stamp in local if not cancelled_instants([stamp]) <= shared]
    carried = carry_cancellations(only_here, old, new) if old is not None else []
    on_server = cancelled_instants(server)
    return [*server, *(s for s in carried if not cancelled_instants([s]) <= on_server)]


def _numbers_match(
    old: Series, new: Series, first_old: datetime, first_new: datetime, key: _Key
) -> bool:
    """Whether the nth occurrence of one series stands for the nth of the other."""
    if old.shape != new.shape:
        return False
    apart = abs(_utc(first_new) - _utc(first_old))
    if not apart and old.zone.key != new.zone.key:
        return True
    if key is _date and apart < _NUDGE and _date(first_new) != _date(first_old):
        return True
    return not (_has(old, key(first_new), key) or _has(new, key(first_old), key))


def _has(series: Series, wanted: date, key: _Key) -> bool:
    return any(
        key(start) == wanted
        for start in takewhile(lambda start: key(start) <= wanted, series.starts())
    )


def _date(start: datetime) -> date:
    return start.date()


def _wall(start: datetime) -> date:
    return start.replace(tzinfo=None)


def _utc(start: datetime) -> datetime:
    return start.astimezone(UTC)
