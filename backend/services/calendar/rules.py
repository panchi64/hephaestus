"""Recurrence rules: the one place that reads an ``RRULE`` and walks its dates.

A rule can come from anyone who sends an invitation, and dateutil walks some for minutes or for
ever without yielding a date. So nothing else in the calendar uses `dateutil.rrule`. `parse_rule`
reads the text by a strict grammar, builds what is walked from the parts it read and never from
the text, checks how much there is to walk, and returns a `Rule`, which stops after `MAX_STEPS`.

Counting what dateutil yields bounds the work only if it yields at every step, and it looks at a
rule's end only when it yields. It does so for a rule that repeats by the week or more often once
the parts that leave dates out are taken away, so `Rule` applies those itself and gives every
walk an end, `_HORIZON_YEARS` from now. A rule by the month or year that yields nothing goes on to
the year 9999, which is few steps; what each costs is bounded by dropping repeated values and
refusing positions no period has.
"""

from __future__ import annotations

import re
from calendar import monthrange
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta, tzinfo
from itertools import islice
from math import prod

from dateutil.rrule import rrule, rrulestr
from icalendar.prop import vRecur

from core.text import clip
from services.calendar.limits import LAST_YEAR, reading

MAX_STEPS = 500_000
_LOOKAHEAD = timedelta(days=366)
_MAX_CHARS = 4000
_HORIZON_YEARS = 100
_MAX_POSITIONS = 12
# The highest number a weekday can have in a period (`5MO` of a month).
_NTH_WEEKDAYS = {"MONTHLY": 5, "YEARLY": 53}

_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_DAY_NAME = f"(?:{'|'.join(_WEEKDAYS)})"
_NUMBERS = r"[+-]?\d{1,3}(?:,[+-]?\d{1,3})*"
_COUNTED = r"0*[1-9]\d{0,8}"
_GRAMMAR = {
    "FREQ": "SECONDLY|MINUTELY|HOURLY|DAILY|WEEKLY|MONTHLY|YEARLY",
    "UNTIL": r"\d{8}(?:T\d{6}Z?)?",
    "COUNT": _COUNTED,
    "INTERVAL": _COUNTED,
    "WKST": _DAY_NAME,
    "BYDAY": rf"(?:[+-]?\d{{1,2}})?{_DAY_NAME}(?:,(?:[+-]?\d{{1,2}})?{_DAY_NAME})*",
    **dict.fromkeys(
        (
            "BYSECOND",
            "BYMINUTE",
            "BYHOUR",
            "BYMONTHDAY",
            "BYYEARDAY",
            "BYWEEKNO",
            "BYMONTH",
            "BYSETPOS",
        ),
        _NUMBERS,
    ),
}
_PERIODS = {
    "SECONDLY": timedelta(seconds=1),
    "MINUTELY": timedelta(minutes=1),
    "HOURLY": timedelta(hours=1),
    "DAILY": timedelta(days=1),
    "WEEKLY": timedelta(weeks=1),
    "MONTHLY": timedelta(days=28),
    "YEARLY": timedelta(days=365),
}
# By frequency, the parts that only leave out dates it would have without them.
_DAY_FILTERS = ("BYMONTH", "BYMONTHDAY", "BYDAY")
_FILTERS = {
    "WEEKLY": ("BYMONTH",),
    "DAILY": _DAY_FILTERS,
    "HOURLY": (*_DAY_FILTERS, "BYHOUR"),
    "MINUTELY": (*_DAY_FILTERS, "BYHOUR", "BYMINUTE"),
    "SECONDLY": (*_DAY_FILTERS, "BYHOUR", "BYMINUTE", "BYSECOND"),
}


# By frequency, the parts RFC 5545 forbids or that would let a dense rule walk for nothing.
_UNUSUAL = {
    "WEEKLY": {"BYMONTHDAY", "BYYEARDAY", "BYWEEKNO"},
    **dict.fromkeys(
        ("DAILY", "HOURLY", "MINUTELY", "SECONDLY"), {"BYSETPOS", "BYYEARDAY", "BYWEEKNO"}
    ),
}


class Rule:
    """The dates of a rule from a start, whose wall clock and zone each keeps."""

    def __init__(self, parts: dict[str, str], dtstart: datetime) -> None:
        self._parts: dict[str, str] = parts
        self._dtstart: datetime = dtstart
        filters = [name for name in _FILTERS.get(parts["FREQ"], ()) if name in parts]
        #: Kept here since dateutil sees every step, and takes no count beside an end.
        self._count: int | None = int(parts["COUNT"]) if "COUNT" in parts else None
        self._kept: list[Callable[[datetime], bool]] = [
            _filter(name, parts[name]) for name in filters
        ]
        own = {*filters, "COUNT"}
        walked = {name: value for name, value in parts.items() if name not in own}
        last_year = min(max(datetime.now(UTC).year, dtstart.year) + _HORIZON_YEARS, 9999)
        if int(walked.get("UNTIL", "9999")[:4]) > last_year or "UNTIL" not in walked:
            walked["UNTIL"] = f"{last_year}1231T235959Z"
        steps = rrulestr(_joined(walked), dtstart=dtstart)
        if not isinstance(steps, rrule):
            raise ValueError("a recurrence rule is a single one")
        self._steps: rrule = steps

    def starts(self, until: datetime | None = None) -> Iterator[datetime]:
        """Every date, or those up to ``until``. Raises :class:`ValueError` after `MAX_STEPS`."""
        left = self._count
        for taken, start in enumerate(_walked(self._steps)):
            if taken >= MAX_STEPS:
                raise ValueError(_TOO_OFTEN)
            if left == 0 or (until is not None and start > until):
                return
            if all(kept(start) for kept in self._kept):
                left = None if left is None else left - 1
                yield start

    def between(self, first: datetime, last: datetime) -> list[datetime]:
        """The dates from ``first`` to ``last``, both included."""
        return [start for start in self.starts(last) if start >= first]

    def require_dates(self) -> None:
        """Raise :class:`ValueError` for a rule whose dates never come, whenever it ends."""
        if next(self.starts(), None) is not None:
            return
        parts = {name: value for name, value in self._parts.items() if name != "UNTIL"}
        if "UNTIL" not in self._parts or next(Rule(parts, self._dtstart).starts(), None) is None:
            raise ValueError("a recurrence rule names dates that never come")

    def require_walkable(self, most: int = MAX_STEPS) -> None:
        """Raise :class:`ValueError` for a rule that repeats too often, from too long ago, to be
        walked to a year from now each time the calendar is shown."""
        parts = self._parts
        until = max(datetime.now(UTC), self._dtstart) + _LOOKAHEAD
        if "UNTIL" in parts:
            last = datetime.strptime(parts["UNTIL"][:8], "%Y%m%d").replace(tzinfo=UTC)
            until = min(until, last + timedelta(days=2)) if last.year <= LAST_YEAR else until
        periods = (until - self._dtstart) / _PERIODS[parts["FREQ"]] / _interval(parts)
        steps = periods * _dates_in_a_period(parts)
        if "COUNT" in parts and not self._kept and "BYSETPOS" not in parts:
            steps = min(steps, int(parts["COUNT"]))
        if steps > most:
            raise ValueError(_TOO_OFTEN)


_TOO_OFTEN = "the event repeats too often, over too long a time, to be shown"


def _walked(steps: rrule) -> Iterator[datetime]:
    """dateutil's dates. It fails with an ``IndexError`` on some rules it has accepted."""
    try:
        yield from steps
    except (LookupError, ArithmeticError) as exc:
        raise ValueError("a recurrence rule's dates can't be worked out") from exc


def rule_parts(rule: str) -> dict[str, str]:
    """A rule's parts by name, in capitals. Raises :class:`ValueError` for any text that RFC 5545
    doesn't allow, save a leading ``RRULE:`` and a trailing semicolon, which some apps write."""
    if len(rule) > _MAX_CHARS:
        raise ValueError("a recurrence rule is not that long")
    text = rule.strip().upper().removeprefix("RRULE:").removesuffix(";")
    parts: dict[str, str] = {}
    for part in text.split(";"):
        name, _, value = part.partition("=")
        if name not in _GRAMMAR or re.fullmatch(_GRAMMAR[name], value, re.ASCII) is None:
            raise ValueError(f"a recurrence rule can't have {clip(part, 60)!r}")
        if name in parts:
            raise ValueError(f"a recurrence rule has one {name}")
        parts[name] = ",".join(dict.fromkeys(value.split(",")))
    if "FREQ" not in parts:
        raise ValueError("a recurrence rule needs a FREQ")
    # In a yearly rule that names months, a weekday is counted within the month.
    counted = "MONTHLY" if "BYMONTH" in parts else "YEARLY"
    most = _NTH_WEEKDAYS.get(counted if parts["FREQ"] == "YEARLY" else parts["FREQ"], 99)
    weekdays = parts.get("BYDAY", "").split(",")
    if any(int(value[:-2].lstrip("+-") or 0) > most for value in weekdays):
        raise ValueError(f"a {parts['FREQ']} recurrence rule has no such weekday")
    unusual = _UNUSUAL.get(parts["FREQ"], set()) & parts.keys()
    if unusual:
        raise ValueError(f"a {parts['FREQ']} recurrence rule can't have {min(unusual)}")
    _require_positions(parts)
    return parts


def _require_positions(parts: dict[str, str]) -> None:
    """Raise :class:`ValueError` for a ``BYSETPOS`` that a period can't meet, or that names more
    positions than any app writes."""
    positions = [abs(int(value)) for value in parts.get("BYSETPOS", "").split(",") if value]
    if len(positions) > _MAX_POSITIONS:
        raise ValueError("a recurrence rule can't have that many positions")
    if positions and max(positions) > _dates_in_a_period(parts):
        raise ValueError("a recurrence rule names a position that never comes")
    if positions and parts["FREQ"] == "WEEKLY" and "BYMONTH" in parts:
        raise ValueError("a WEEKLY recurrence rule can't have BYSETPOS and BYMONTH")


def canonical_rrule(rule: str) -> str:
    """The rule in RFC 5545's own canonical part order, via the same serializer the ICS
    layer writes with. Stored rules are canonicalized on write so an export→import
    round-trip comes back **byte-identical** — otherwise ``FREQ=WEEKLY;BYDAY=MO;COUNT=6``
    returns as ``FREQ=WEEKLY;COUNT=6;BYDAY=MO``, semantically the same rule but a
    gratuitous difference in every comparison and diff. One that `rule_parts` refuses comes back
    as written."""
    try:
        with reading("the rule"):
            return vRecur(vRecur.from_ical(_joined(rule_parts(rule)))).to_ical().decode()
    except ValueError:
        return rule.strip()


def normalize_rrule(rule: str, zone: tzinfo, *, all_day: bool) -> str:
    """Rewrite an ``UNTIL`` into the UTC form ``dateutil`` accepts alongside an aware
    ``dtstart``. A floating ``UNTIL=20260630T235900`` is read in the expansion zone. So is a
    date-only one, which counts that whole day in on a timed series, as other calendar apps
    do. An already-UTC value is left alone."""
    parts = rule_parts(rule)
    if "UNTIL" in parts:
        parts["UNTIL"] = _until_in_utc(parts["UNTIL"], UTC if all_day else zone, all_day=all_day)
    return _joined(parts)


def parse_rule(rule: str, dtstart: datetime, *, all_day: bool) -> Rule:
    """The dates of ``rule`` from ``dtstart``, which must be aware. Raises :class:`ValueError`
    for a rule that can't be read, or that there is too much of to walk."""
    try:
        with reading("the rule"):
            text = normalize_rrule(rule, dtstart.tzinfo or UTC, all_day=all_day)
            found = Rule(rule_parts(text), dtstart)
            found.require_walkable()
            return found
    except ValueError as exc:
        raise ValueError(f"invalid recurrence rule {clip(rule, 200)!r}: {exc}") from exc


def accept_rule(rule: str, dtstart: datetime, *, all_day: bool) -> None:
    """Raise :class:`ValueError` unless a new event may repeat by ``rule``. It has to leave room to
    grow: one stored now is still walked in the years to come."""
    found = parse_rule(rule, dtstart, all_day=all_day)
    found.require_walkable(MAX_STEPS // 2)
    found.require_dates()


def following_start(rule: str, old: datetime, new: datetime) -> str:
    """The rule of a series whose start moved from ``old`` to ``new``, both on its own clock.

    A rule that only names the day it starts on (`FREQ=WEEKLY;BYDAY=MO` from a Monday) names
    the new day instead; otherwise the series would never fall on its own start.
    """
    parts = rule_parts(rule)
    named = {
        "WEEKLY": ("BYDAY", _WEEKDAYS[old.weekday()], _WEEKDAYS[new.weekday()]),
        "MONTHLY": ("BYMONTHDAY", str(old.day), str(new.day)),
    }.get(parts["FREQ"])
    if named is None or {part for part in parts if part.startswith("BY")} != {named[0]}:
        return rule
    name, was, now = named
    return canonical_rrule(_joined(parts | {name: now})) if parts[name] == was else rule


def require_zone_rules(definition: str) -> None:
    """Raise :class:`ValueError` unless each rule of a ``VTIMEZONE`` is one that a clock changes
    by: yearly or monthly, on single dates. dateutil reads that text itself, so its lines are
    taken apart here as they are there."""
    lines: list[str] = []
    for line in filter(None, map(str.rstrip, definition.splitlines())):
        if lines and line[0] == " ":
            lines[-1] += line[1:]
        else:
            lines.append(line)
    for line in lines:
        name, _, value = line.partition(":")
        name = name.partition(";")[0].upper()
        if name == "EXRULE":
            raise ValueError("a time zone's clock doesn't change by an EXRULE")
        if name != "RRULE":
            continue
        parts = rule_parts(value)
        if parts["FREQ"] not in ("YEARLY", "MONTHLY"):
            raise ValueError("a time zone's clock changes by the year or month")
        # dateutil walks this from the zone's own start, where the parts that thin or end a rule
        # can fall otherwise than from here. So it is judged without them.
        thinned = {"INTERVAL", "COUNT", "UNTIL"}
        densest = {name: value for name, value in parts.items() if name not in thinned}
        rule = parse_rule(_joined(densest), _BEFORE_ZONES, all_day=False)
        rule.require_dates()
        some = list(islice(rule.starts(), 14))
        if len(some) == 14 and some[-1] - some[0] < timedelta(days=365):
            raise ValueError("a time zone's clock doesn't change that often")


# Where Windows' definitions begin.
_BEFORE_ZONES = datetime(1601, 1, 1, tzinfo=UTC)


def _joined(parts: dict[str, str]) -> str:
    return ";".join(f"{name}={value}" for name, value in parts.items())


def _interval(parts: dict[str, str]) -> int:
    return int(parts.get("INTERVAL", "1"))


def _until_in_utc(raw: str, zone: tzinfo, *, all_day: bool) -> str:
    if raw.endswith("Z"):
        return raw
    if len(raw) == 8:
        moment = datetime.strptime(raw, "%Y%m%d").replace(tzinfo=zone)
        if not all_day:
            moment = moment.replace(hour=23, minute=59, second=59)
    else:
        moment = datetime.strptime(raw, "%Y%m%dT%H%M%S").replace(tzinfo=zone)
    try:
        until = moment.astimezone(UTC)
    except OverflowError:
        # Some apps write the last day there is for a series that never ends.
        until = moment.replace(tzinfo=UTC)
    return f"{until:%Y%m%dT%H%M%SZ}"


def _filter(name: str, values: str) -> Callable[[datetime], bool]:
    """Whether a date is among those a part keeps."""
    listed = values.split(",")
    if name == "BYDAY":
        # A number has no meaning in a rule that isn't by the month or year.
        days = {_WEEKDAYS.index(value[-2:]) for value in listed}
        return lambda start: start.weekday() in days
    numbers = set(map(int, listed))
    if name == "BYMONTHDAY":
        return lambda start: start.day in numbers or start.day - _month_length(start) in numbers
    fields: dict[str, Callable[[datetime], int]] = {
        "BYMONTH": lambda start: start.month,
        "BYHOUR": lambda start: start.hour,
        "BYMINUTE": lambda start: start.minute,
        "BYSECOND": lambda start: start.second,
    }
    field = fields[name]
    return lambda start: field(start) in numbers


def _month_length(start: datetime) -> int:
    """One more than the days of the month, so that its last day less this is -1."""
    return monthrange(start.year, start.month)[1] + 1


def _dates_in_a_period(parts: dict[str, str]) -> int:
    """How many dates a rule can have in one of its periods, before any are left out."""
    freq = parts["FREQ"]
    finer = [name for name in ("BYHOUR", "BYMINUTE", "BYSECOND") if name in parts]
    times = prod(
        len(set(parts[name].split(","))) for name in finer if name not in _FILTERS.get(freq, ())
    )
    by_day = {"BYDAY", "BYMONTHDAY", "BYYEARDAY", "BYWEEKNO"} & parts.keys()
    days = {"MONTHLY": 31, "YEARLY": 366}.get(freq, 1) if by_day else 1
    if freq == "WEEKLY" and by_day:
        days = len({value[-2:] for value in parts["BYDAY"].split(",")})
    if freq == "YEARLY" and not by_day and "BYMONTH" in parts:
        days = len(set(parts["BYMONTH"].split(",")))
    return times * days
