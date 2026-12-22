"""Reading what a ``VEVENT`` of a server's document says, and writing texts and times into it in
the form the document has them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Literal

from icalendar.prop import vDDDTypes, vText

from core.serde import as_utc
from services.calendar.ics import ParsedEvent, exdate_stamps, moment_of, parse_event
from services.calendar.ics_document import (
    EventLines,
    SeriesMismatch,
    param_names,
    without_param,
)
from services.calendar.overrides import plain
from services.calendar.recurrence import parse_zone
from services.calendar.schedule import Timed
from services.calendar.zones import named_zone

_DAY = timedelta(days=1)
# Other apps' second form of a text, which they show instead of it.
_RESTATEMENTS = {
    "DESCRIPTION": "X-ALT-DESC",
    "LOCATION": "X-APPLE-STRUCTURED-LOCATION",
}


@dataclass(frozen=True)
class Form:
    """How a property writes a moment: as a date, in UTC, or on a zone's wall clock."""

    kind: Literal["date", "utc", "wall"]
    params: str
    zone: tzinfo

    @classmethod
    def of(cls, event: Timed) -> Form:
        if event.all_day:
            return cls("date", ";VALUE=DATE", UTC)
        if event.timezone == "UTC":
            return cls("utc", "", UTC)
        return cls("wall", f";TZID={event.timezone}", parse_zone(event.timezone))

    @property
    def shared_params(self) -> str:
        """The parameters another property may write its moments with."""
        params = self.params
        for name in param_names(params):
            if name not in ("TZID", "VALUE"):
                params = without_param(params, name)
        return params

    def is_named(self, timezone: str) -> bool:
        key: object = getattr(self.zone, "key", "UTC" if self.zone is UTC else None)
        return key == timezone

    def can_say(self, moment: datetime) -> bool:
        """Whether the form tells the moment apart from others. The second pass of an hour that
        a clock repeats is written like the first."""
        return self.kind != "wall" or not moment.astimezone(self.zone).fold

    def value(self, moment: datetime) -> str:
        if self.kind == "date":
            return f"{moment:%Y%m%d}"
        if self.kind == "utc":
            return f"{moment.astimezone(UTC):%Y%m%dT%H%M%SZ}"
        return f"{moment.astimezone(self.zone):%Y%m%dT%H%M%S}"


IN_UTC = Form("utc", "", UTC)


def form_of(event: EventLines, name: str) -> Form:
    """The form a property of the event has now."""
    lines = event.named(name)
    if len(lines) != 1:
        raise SeriesMismatch(f"the server's copy has no readable {name}")
    _, params, value = lines[0].parts
    moment = _moment(event, name)
    if not isinstance(moment, datetime):
        return Form("date", params, UTC)
    if value.strip().upper().endswith("Z"):
        return Form("utc", params, UTC)
    # A floating time is read as UTC, as the import does.
    zone = named_zone(event.component.get(name), moment) or moment.tzinfo or UTC
    return Form("wall", params, zone)


def instant_of(event: EventLines, name: str) -> datetime:
    moment = _moment(event, name)
    if isinstance(moment, datetime):
        return as_utc(moment)
    return datetime.combine(moment, time.min, tzinfo=UTC)


def parsed(event: EventLines) -> ParsedEvent:
    try:
        return parse_event(event.component)
    except (ValueError, TypeError, AttributeError) as exc:
        raise SeriesMismatch("the server's copy can't be read") from exc


def exdates_of(master: EventLines, form: Form) -> list[str]:
    return exdate_stamps(master.component, form.kind == "date")


def text_of(event: EventLines, name: str) -> str:
    return plain(str(event.component.get(name) or ""))


def set_text(event: EventLines, name: str, text: str | None) -> None:
    if name in _RESTATEMENTS:
        event.write(_RESTATEMENTS[name])
    if not text or not plain(text):
        event.write(name)
        return
    present = event.named(name)
    params = without_param(present[0].parts[1], "ALTREP") if present else ""
    event.write(name, (params, vText(text).to_ical().decode()))


def set_times(event: EventLines, start: datetime, end: datetime, form: Form | None) -> None:
    """Write when an event begins and ends, in ``form`` or in the form each already has."""
    begins = form or form_of(event, "DTSTART")
    if form is not None or start.astimezone(UTC) != instant_of(event, "DTSTART"):
        event.write("DTSTART", (begins.params, begins.value(start)))
    if event.named("DTEND"):
        ends = form or form_of(event, "DTEND")
        if form is not None or end != instant_of(event, "DTEND"):
            _write_end(event, end, ends)
        return
    lasts = end - start.astimezone(UTC)
    if event.named("DURATION"):
        duration = event.component.get("duration")
        kept = isinstance(duration, vDDDTypes) and duration.dt == lasts
        if not kept or form is not None:
            event.write("DURATION", ("", _duration(lasts, whole_days=begins.kind == "date")))
    elif lasts != (_DAY if begins.kind == "date" else timedelta(0)):
        _write_end(event, end, begins)


def _write_end(event: EventLines, end: datetime, form: Form) -> None:
    # An end may be in UTC beside a start on a zone's clock (RFC 5545 §3.8.2.2).
    form = form if form.can_say(end) else IN_UTC
    event.write("DTEND", (form.params, form.value(end)))


def raise_sequence(event: EventLines) -> None:
    """Mark a new time as a new revision (RFC 5546 §2.1.4), so that guests' apps take it."""
    present = event.named("SEQUENCE")
    value = present[0].parts[2].strip() if present else "0"
    event.write("SEQUENCE", ("", str(int(value) + 1 if value.isdecimal() else 1)))


def stamp(events: Iterable[EventLines]) -> None:
    """Say that the events were changed now."""
    now = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    for event in events:
        event.write("DTSTAMP", ("", now), after="UID")
        if event.named("LAST-MODIFIED"):
            event.write("LAST-MODIFIED", ("", now))


def _moment(event: EventLines, name: str) -> date | datetime:
    try:
        return moment_of(event.component.get(name))
    except TypeError as exc:
        raise SeriesMismatch(f"the server's copy has no readable {name}") from exc


def _duration(lasts: timedelta, *, whole_days: bool) -> str:
    if whole_days:
        return f"P{lasts.days}D"
    # In hours and below, which are exact: a nominal day can be 23 or 25 of them.
    minutes, seconds = divmod(int(lasts.total_seconds()), 60)
    hours, minutes = divmod(minutes, 60)
    parts = ((hours, "H"), (minutes, "M"), (seconds, "S"))
    return "PT" + ("".join(f"{count}{unit}" for count, unit in parts if count) or "0S")
