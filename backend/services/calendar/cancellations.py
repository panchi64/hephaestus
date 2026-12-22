"""Which occurrences of a series stay cancelled, and which is its last, when the series or the
server's copy of it changes.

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

from collections import deque
from collections.abc import Callable, Iterator, Sequence, Set
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from functools import cached_property
from itertools import islice, takewhile
from zoneinfo import ZoneInfo

from core.serde import as_utc
from services.calendar.recurrence import (
    cancelled_instants,
    canonical_rrule,
    parse_rule,
    parse_zone,
)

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
        `BYDAY=TU` do, `BYDAY=MO` and `BYDAY=TU,TH` don't. A rule that names no day repeats
        on its start's, so it has the shape of one that names that day."""
        freq = self.parts.get("FREQ", "")
        counted = {
            name: value.count(",")
            for name, value in self.parts.items()
            if name not in ("FREQ", "INTERVAL", "COUNT", "UNTIL", "WKST")
        }
        if not counted:
            implied = {
                "WEEKLY": ("BYDAY",),
                "MONTHLY": ("BYMONTHDAY",),
                "YEARLY": ("BYMONTH", "BYMONTHDAY"),
            }
            counted = dict.fromkeys(implied.get(freq, ()), 0)
        return {
            **counted,
            "FREQ": freq,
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
    kept = sorted(_utc(start) for start in counterparts(cancelled, old, new).values())
    return [moment.isoformat() for moment in dict.fromkeys(kept)]


def counterparts(moments: Set[datetime], old: Series, new: Series) -> dict[datetime, datetime]:
    """The occurrence of ``new`` that each occurrence of ``old`` stands for, by the module's
    rule: from the old one's instant to the new one's start on its series' clock. A moment
    with no occurrence in either series is left out."""
    first_old, first_new = next(old.starts(), None), next(new.starts(), None)
    if not moments or first_old is None or first_new is None:
        return {}

    last = max(moments)
    # A day past the last one, because a clock change can put starts slightly out of order.
    reached = takewhile(lambda start: _utc(start) - _DAY <= last, old.starts())
    found = {number: start for number, start in enumerate(reached) if _utc(start) in moments}
    if not found:
        return {}

    key = _date if old.once_a_day and new.once_a_day else _wall
    if _numbers_match(old, new, first_old, first_new, key):
        numbered = enumerate(islice(new.starts(), max(found) + 1))
        return {_utc(found[number]): start for number, start in numbered if number in found}
    keys = {key(start): _utc(start) for start in found.values()}
    until = max(keys)
    shared = takewhile(lambda start: key(start) <= until, new.starts())
    return {keys[key(start)]: start for start in shared if key(start) in keys}


def carry_until(old: Series, new: Series) -> str:
    """The rule of ``new``, a series that ``old`` was moved to, ending on the occurrence that
    stands for the last one of ``old``.

    An ``UNTIL`` that still ends it there stays as it is. Otherwise it becomes that
    occurrence's start in the form it had, or in the one RFC 5545 wants after a switch to or
    from all-day.
    """
    until = old.parts.get("UNTIL")
    if until is None or old == new:
        return new.rrule
    last = next(iter(deque(old.starts(), maxlen=1)), None)
    if last is None:
        return new.rrule
    unended = ";".join(f"{name}={v}" for name, v in new.parts.items() if name != "UNTIL")
    endless = replace(new, rrule=unended)
    end = counterparts({_utc(last)}, old, endless).get(_utc(last))
    if end is None:
        return new.rrule

    utc = f"{_utc(end):%Y%m%dT%H%M%SZ}"
    midnight = end.replace(hour=0, minute=0, second=0, microsecond=0)
    # On a timed series a date ends at its first moment, so the last occurrence is before it.
    day = end if new.all_day or end == midnight else end + _DAY
    if old.all_day != new.all_day:
        forms = [f"{end:%Y%m%d}" if new.all_day else utc]
    elif len(until) == len("20260101"):
        forms = [until, f"{day:%Y%m%d}", utc]
    elif until.endswith("Z"):
        forms = [until, utc]
    else:
        forms = [until, f"{end:%Y%m%dT%H%M%S}", utc]
    for form in forms:
        ended = replace(new, rrule=canonical_rrule(f"{endless.rrule};UNTIL={form}"))
        if _ends_at(ended, end, endless):
            return ended.rrule
    return new.rrule


def _ends_at(series: Series, end: datetime, endless: Series) -> bool:
    """Whether ``series``, which is ``endless`` cut short, has its last occurrence at ``end``."""
    following = next((start for start in endless.starts() if start > end), None)
    reached = deque(takewhile(lambda start: start <= end, series.starts()), maxlen=1)
    if not reached or reached[-1] != end:
        return False
    return following is None or not _has(series, _wall(following), _wall)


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
