"""Changes to a server's own calendar document that leave the rest of it byte for byte.

Writing our export over a server's object would drop what the store doesn't model: attendees,
alarms, attachments, the server's own fields. So the document is parsed only to find where a
change goes, and the change is made on its lines.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta

from icalendar import Event as IEvent
from icalendar.prop import vDDDTypes, vRecur, vText

from core.serde import as_utc
from services.calendar.ics import exdate_stamps, moment_of, read_components
from services.calendar.recurrence import cancelled_instants, parse_rule

# RFC 5545 breaks lines only at a newline; `str.splitlines` would also break at characters
# that may be inside a value.
_PHYSICAL_LINE = re.compile(r"[^\n]*\n|[^\n]+\Z")
_NAME = re.compile(r"[A-Za-z0-9-]+")
# A parameter and its value, whose quoted parts may hold any separator.
_PARAMETER = re.compile(r';([A-Za-z0-9-]+)=((?:"[^"]*"|[^";:])*)')


class SeriesMismatch(Exception):
    """The document doesn't hold the series or the occurrence the change is about."""


@dataclass
class _Block:
    """The physical lines of one ``VEVENT``, ``END`` included, and where each of its own
    properties ends. An alarm's properties are not its own."""

    first: int
    end: int = 0
    properties: list[tuple[str, int]] = field(default_factory=list)


def without_occurrence(document: str, uid: str, start: datetime) -> str | None:
    """The document with one occurrence of a series cancelled: its start added as an
    ``EXDATE`` in the form of the series' ``DTSTART``, and its override removed.

    Args:
        document: The server's object, holding the series and any overrides.
        uid: The series' ``UID``.
        start: The occurrence's original start.

    Returns:
        The changed document, or ``None`` when the occurrence is already cancelled in it.

    Raises:
        SeriesMismatch: The document has no such series, or the series no such occurrence.
    """
    try:
        components = read_components(document)
    except ValueError as exc:
        raise SeriesMismatch("the server's copy can't be read") from exc
    lines = [found.group() for found in _PHYSICAL_LINE.finditer(document)]
    blocks = _event_blocks(lines)
    if len(blocks) != len(components):
        raise SeriesMismatch("the server's copy can't be read")

    events = [pair for pair in zip(components, blocks, strict=True) if _uid(pair[0]) == uid]
    series = [pair for pair in events if pair[0].get("recurrence-id") is None]
    if len(series) != 1:
        raise SeriesMismatch("the server's copy has no such series")
    master, block = series[0]
    occurrence = _occurrence(master, as_utc(start))

    drop: set[int] = set()
    for component, override in events:
        if component is not master and _replaces(component, occurrence):
            drop.update(range(override.first, override.end))
    already = cancelled_instants(_exdates(master, occurrence.all_day))
    if occurrence.at in already and not drop:
        return None
    if occurrence.at not in already:
        last = max(end for name, end in block.properties if name in ("DTSTART", "RRULE", "EXDATE"))
        ending = "\r\n" if lines[last - 1].endswith("\r\n") else "\n"
        lines[last - 1] += _exdate(lines, block, occurrence) + ending
    return "".join(line for number, line in enumerate(lines) if number not in drop)


@dataclass(frozen=True)
class _Occurrence:
    """One occurrence, as an instant and on the clock its series repeats on."""

    at: datetime
    wall: datetime
    all_day: bool


def _occurrence(master: IEvent, start: datetime) -> _Occurrence:
    """The series' occurrence starting at ``start``."""
    rrule = master.get("rrule")
    try:
        first = moment_of(master.get("dtstart"))
    except TypeError as exc:
        raise SeriesMismatch("the server's copy has no readable start") from exc
    if not isinstance(rrule, vRecur | vText):
        raise SeriesMismatch("the event doesn't repeat on the server")
    all_day = not isinstance(first, datetime)
    if not isinstance(first, datetime):
        dtstart = datetime.combine(first, time.min, tzinfo=UTC)
    else:
        dtstart = first if first.tzinfo is not None else first.replace(tzinfo=UTC)
    try:
        rule = parse_rule(rrule.to_ical().decode(), dtstart, all_day=all_day)
    except ValueError as exc:
        raise SeriesMismatch("the server's copy repeats by a rule that can't be read") from exc
    # Read back from the rule, so an occurrence in an hour the clocks skip keeps its own time.
    day = timedelta(days=1)
    for wall in rule.between(start - day, start + day, inc=True):
        if wall.astimezone(UTC) == start:
            return _Occurrence(at=start, wall=wall, all_day=all_day)
    raise SeriesMismatch("the series on the server has no occurrence at that time")


def _replaces(override: IEvent, occurrence: _Occurrence) -> bool:
    """Whether an override is the one for ``occurrence``."""
    named = override.get("recurrence-id")
    if isinstance(named, vDDDTypes) and "RANGE" in named.params:
        raise SeriesMismatch("the series on the server changes partway, from one date on")
    try:
        moment = moment_of(named)
    except TypeError:
        return False
    if isinstance(moment, datetime):
        return as_utc(moment) == occurrence.at
    return moment == occurrence.wall.date()


def _exdates(master: IEvent, all_day: bool) -> list[str]:
    try:
        return exdate_stamps(master, all_day)
    except TypeError:
        # Dates on a timed series, which cancel nothing.
        return []


def _exdate(lines: list[str], block: _Block, occurrence: _Occurrence) -> str:
    """The ``EXDATE`` line for ``occurrence``, in the form of the series' ``DTSTART``: a date,
    UTC, or a wall-clock time with the same zone."""
    before = block.first
    for name, end in block.properties:
        if name == "DTSTART":
            break
        before = end
    else:
        raise SeriesMismatch("the server's copy has no readable start")
    dtstart = _unfolded(lines[before:end])
    params = "".join(
        f";{found[1].upper()}={found[2]}"
        for found in _PARAMETER.finditer(dtstart)
        if found[1].upper() in ("TZID", "VALUE")
    )
    if occurrence.all_day:
        value = f"{occurrence.wall:%Y%m%d}"
    elif dtstart.upper().endswith("Z"):
        value = f"{occurrence.at:%Y%m%dT%H%M%SZ}"
    else:
        value = f"{occurrence.wall:%Y%m%dT%H%M%S}"
    return f"EXDATE{params}:{value}"


def _event_blocks(lines: list[str]) -> list[_Block]:
    blocks: list[_Block] = []
    open_components: list[str] = []
    number = 0
    while number < len(lines):
        end = number + 1
        while end < len(lines) and lines[end][0] in " \t":
            end += 1
        text = _unfolded(lines[number:end])
        found = _NAME.match(text)
        name = found.group().upper() if found else ""
        value = text.rpartition(":")[2].strip().upper()
        if name == "BEGIN":
            open_components.append(value)
            if value == "VEVENT":
                blocks.append(_Block(first=number))
        elif name == "END":
            if value == "VEVENT" and blocks:
                blocks[-1].end = end
            if open_components:
                _ = open_components.pop()
        elif open_components[-1:] == ["VEVENT"]:
            blocks[-1].properties.append((name, end))
        number = end
    return blocks


def _unfolded(lines: list[str]) -> str:
    first, *rest = (line.rstrip("\r\n") for line in lines)
    return first + "".join(line[1:] for line in rest)


def _uid(component: IEvent) -> str:
    return str(component.get("uid"))
