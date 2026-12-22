"""Changes to a server's own calendar document that leave the rest of it byte for byte.

Writing our export over a server's object would drop what the store doesn't model: attendees,
alarms, attachments, the server's own fields. So only the lines a change is about are written
(`ics_document.py`), and a change the document can't take safely is refused with a reason.

An override is a changed copy of one occurrence. What it still has in common with its series
follows the series: a new title reaches the overrides that kept the old one, and one that was
never moved moves along. Which occurrence it overrides follows `cancellations.py`, and an
override whose occurrence is gone goes too.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Literal

from icalendar.prop import vDDDTypes, vRecur, vText

from core.serde import as_utc
from services.calendar.cancellations import Series, carry_cancellations, counterparts
from services.calendar.ics import ParsedEvent, exdate_stamps, moment_of, parse_event
from services.calendar.ics_document import (
    Document,
    EventLines,
    Line,
    SeriesMismatch,
    param_names,
    param_value,
    without_param,
)
from services.calendar.recurrence import (
    cancelled_instants,
    canonical_rrule,
    normalize_rrule,
    parse_rule,
    parse_zone,
)
from services.calendar.service import EventView
from services.calendar.zones import named_zone

_DAY = timedelta(days=1)
# Other apps' second form of a text, which they show instead of it.
_RESTATEMENTS = {
    "DESCRIPTION": "X-ALT-DESC",
    "LOCATION": "X-APPLE-STRUCTURED-LOCATION",
}


# --- cancelling one occurrence ----------------------------------------------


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
    doc = Document(document)
    master, overrides = doc.series(uid)
    form = _form(master, "DTSTART")
    wall = _occurrence(master, form, as_utc(start))
    replaced = [override for override in overrides if _overrides(override, wall)]
    already = as_utc(start) in cancelled_instants(_exdates(master, form))
    if already and not replaced:
        return None
    for override in replaced:
        override.remove()
    if not already:
        master.add("EXDATE", form.exdate_params, form.value(wall))
    return doc.render()


def _occurrence(master: EventLines, form: _Form, start: datetime) -> datetime:
    """The series' occurrence at ``start``, on its own clock. Read back from the rule, so one
    in an hour the clocks skip keeps its own time."""
    rrule = master.component.get("rrule")
    if not isinstance(rrule, vRecur | vText):
        raise SeriesMismatch("the event doesn't repeat on the server")
    dtstart = _instant_of(master, "DTSTART").astimezone(form.zone)
    try:
        rule = parse_rule(rrule.to_ical().decode(), dtstart, all_day=form.kind == "date")
    except ValueError as exc:
        raise SeriesMismatch("the server's copy repeats by a rule that can't be read") from exc
    for wall in rule.between(start - _DAY, start + _DAY, inc=True):
        if wall.astimezone(UTC) == start:
            return wall
    raise SeriesMismatch("the series on the server has no occurrence at that time")


def _overrides(override: EventLines, wall: datetime) -> bool:
    """Whether an override is the one for the occurrence at ``wall``."""
    _refuse_range(override)
    try:
        moment = moment_of(override.component.get("recurrence-id"))
    except TypeError:
        return False
    if isinstance(moment, datetime):
        return as_utc(moment) == wall.astimezone(UTC)
    return moment == wall.date()


# --- editing the event ------------------------------------------------------


def with_edits(document: str, uid: str, before: EventView, after: EventView) -> str | None:
    """The document with the difference between two states of the stored event applied.

    A text is written only when the edit changed it. Start, end, zone, all-day and rule are
    one thing: an edit to any of them writes all, as ``after`` has them.

    Returns:
        The changed document, or ``None`` when it already says all of it.

    Raises:
        SeriesMismatch: The document has no such event, or can't take the change safely.
    """
    doc = Document(document)
    master, overrides = doc.series(uid)
    texts = (
        ("SUMMARY", before.title, after.title),
        ("DESCRIPTION", before.description, after.description),
        ("LOCATION", before.location, after.location),
    )
    for name, old, new in texts:
        if _plain(old) != _plain(new):
            _set_text(name, new or "", master, overrides)
    if schedule_of(before) != schedule_of(after):
        _reschedule(doc, master, overrides, after)

    if not doc.changed:
        return None
    now = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    for event in [event for event in (master, *overrides) if event.changed] or [master]:
        event.write("DTSTAMP", ("", now), after="UID")
        if event.named("LAST-MODIFIED"):
            event.write("LAST-MODIFIED", ("", now))
    return doc.render()


def schedule_in(document: str, uid: str) -> tuple[object, ...]:
    """When the event in a server's document happens, as `schedule_of` gives it."""
    return schedule_of(_parsed(Document(document).series(uid)[0]))


def schedule_of(event: EventView | ParsedEvent) -> tuple[object, ...]:
    """When an event happens: its start, end, zone, all-day and rule."""
    rule = canonical_rrule(event.rrule) if event.rrule else None
    return event.starts_at, event.ends_at, event.timezone, event.all_day, rule


def _set_text(name: str, text: str, master: EventLines, overrides: list[EventLines]) -> None:
    shared = _text(master, name)
    if shared == _plain(text):
        return
    for event in (master, *(each for each in overrides if _text(each, name) == shared)):
        if name in _RESTATEMENTS:
            event.write(_RESTATEMENTS[name])
        if not _plain(text):
            event.write(name)
            continue
        present = event.named(name)
        params = without_param(present[0].parts[1], "ALTREP") if present else ""
        event.write(name, (params, vText(text).to_ical().decode()))


def _text(event: EventLines, name: str) -> str:
    return _plain(str(event.component.get(name) or ""))


def _plain(text: str | None) -> str:
    return (text or "").replace("\r\n", "\n").strip()


def _reschedule(
    doc: Document, master: EventLines, overrides: list[EventLines], after: EventView
) -> None:
    present = _parsed(master)
    if schedule_of(present) == schedule_of(after):
        return
    old_form = _form(master, "DTSTART")
    kept_form = (present.timezone, present.all_day) == (after.timezone, after.all_day)
    form = None if kept_form else _Form.of(after)
    _refuse_unsafe(master, overrides, present, after, old_form)

    old, new = _series(present), _series(after)
    if new is not None and old != new:
        first = next(new.starts(), None)
        if first is None or first.astimezone(UTC) != after.starts_at:
            raise SeriesMismatch(
                "the new start isn't one of the dates the series repeats on, so change how it "
                + "repeats too"
            )
    if old is not None:
        _move_overrides(overrides, present, after, old, new, form)
    if old is not None and old != new:
        cancelled = _exdates(master, old_form)
        carried = carry_cancellations(cancelled, old, new) if new else []
        if form is not None or cancelled_instants(carried) != cancelled_instants(cancelled):
            _write_exdates(master, carried, new, form or old_form)
    _set_times(master, after.starts_at, after.ends_at, form)
    if form is not None or schedule_of(present)[-1] != schedule_of(after)[-1]:
        rule = _rule_text(after.rrule, after, present) if after.rrule else None
        master.write("RRULE", *([("", rule)] if rule else []))
    if form is not None and form.kind == "wall":
        doc.add_timezone(after.timezone, after.starts_at.date())
    for event in (master, *overrides):
        if event.changed:
            _raise_sequence(event)


def _refuse_unsafe(
    master: EventLines,
    overrides: list[EventLines],
    present: ParsedEvent,
    after: EventView,
    form: _Form,
) -> None:
    """Refuse a change of schedule that the store's model of the series can't carry over."""
    # Dates can also repeat by a list alone, without a rule.
    if master.named("RDATE") or master.named("EXRULE") or (overrides and present.rrule is None):
        raise SeriesMismatch("the series has extra dates Hephaestus can't carry over")
    if present.rrule is None:
        return
    if form.kind == "wall" and not form.is_named(present.timezone):
        raise SeriesMismatch("the series is in a time zone Hephaestus can't read")
    written = sum(line.parts[2].count(",") + 1 for line in master.named("EXDATE"))
    if written != len(_exdates(master, form)):
        raise SeriesMismatch("the series cancels dates in a form Hephaestus can't carry over")
    for override in overrides:
        _refuse_range(override)
        moved = _parsed(override).starts_at != _instant_of(override, "RECURRENCE-ID")
        if moved and present.all_day != after.all_day:
            raise SeriesMismatch("one date of the series has a time of its own")


def _refuse_range(override: EventLines) -> None:
    if any("RANGE" in param_names(line.parts[1]) for line in override.named("RECURRENCE-ID")):
        raise SeriesMismatch("the series on the server changes partway, from one date on")


def _write_exdates(master: EventLines, stamps: list[str], new: Series | None, form: _Form) -> None:
    gone = cancelled_instants(stamps)
    # Matched to themselves, for the occurrences' own wall-clock times.
    starts = counterparts(gone, new, new).values() if new is not None else ()
    master.write("EXDATE", *((form.exdate_params, form.value(start)) for start in sorted(starts)))


def _move_overrides(
    overrides: list[EventLines],
    present: ParsedEvent,
    after: EventView,
    old: Series,
    new: Series | None,
    form: _Form | None,
) -> None:
    """Point each override at the occurrence that stands for its own, and move along those
    that were never moved. ``form`` is how moments are written now, if that changes."""
    ids = [_instant_of(override, "RECURRENCE-ID") for override in overrides]
    known = counterparts(set(ids), old, old)
    if len(known) != len(set(ids)) or len(known) != len(ids):
        raise SeriesMismatch("the server's copy changes a date that the series doesn't have")
    kept = counterparts(set(ids), old, new) if new is not None else {}
    for override, was in zip(overrides, ids, strict=True):
        start = kept.get(was)
        if start is None:
            override.remove()
            continue
        own = _parsed(override)
        at = form or _form(override, "RECURRENCE-ID")
        override.write("RECURRENCE-ID", (at.params, at.value(start)))
        begins = start.astimezone(UTC) if own.starts_at == was else own.starts_at
        length = own.ends_at - own.starts_at
        if own.starts_at == was and length == present.ends_at - present.starts_at:
            length = after.ends_at - after.starts_at
        if (begins, begins + length) != (own.starts_at, own.ends_at) or (
            form is not None and own.starts_at == was
        ):
            _set_times(override, begins, begins + length, form)


def _set_times(event: EventLines, start: datetime, end: datetime, form: _Form | None) -> None:
    """Write when an event begins and ends, in ``form`` or in the form each already has."""
    begins = form or _form(event, "DTSTART")
    if form is not None or start != _instant_of(event, "DTSTART"):
        event.write("DTSTART", (begins.params, begins.value(start)))
    if event.named("DTEND"):
        ends = form or _form(event, "DTEND")
        if form is not None or end != _instant_of(event, "DTEND"):
            event.write("DTEND", (ends.params, ends.value(end)))
        return
    lasts = end - start
    if event.named("DURATION"):
        duration = event.component.get("duration")
        kept = isinstance(duration, vDDDTypes) and duration.dt == lasts
        if not kept or form is not None:
            event.write("DURATION", ("", _duration(lasts, whole_days=begins.kind == "date")))
    elif lasts != (_DAY if begins.kind == "date" else timedelta(0)):
        event.write("DTEND", (begins.params, begins.value(end)))


def _duration(lasts: timedelta, *, whole_days: bool) -> str:
    if whole_days:
        return f"P{lasts.days}D"
    # In hours and below, which are exact: a nominal day can be 23 or 25 of them.
    minutes, seconds = divmod(int(lasts.total_seconds()), 60)
    hours, minutes = divmod(minutes, 60)
    parts = ((hours, "H"), (minutes, "M"), (seconds, "S"))
    return "PT" + ("".join(f"{count}{unit}" for count, unit in parts if count) or "0S")


def _rule_text(rule: str, after: EventView, present: ParsedEvent) -> str:
    """The rule with its ``UNTIL`` in the form the document has now, or as RFC 5545 wants it:
    a date for an all-day series, and UTC otherwise."""
    kept = present.all_day == after.all_day and _until_form(present.rrule) == _until_form(rule)
    if kept:
        return rule
    text = normalize_rrule(rule, parse_zone(after.timezone), all_day=after.all_day)
    if not after.all_day:
        return text
    return re.sub(r"(UNTIL=\d{8})T\w+", r"\1", text)


def _until_form(rule: str | None) -> str | None:
    """The ``UNTIL`` of a rule with every digit alike."""
    found = re.search(r"UNTIL=([0-9TZ]+)", rule or "")
    return re.sub(r"\d", "0", found[1]) if found else None


def _raise_sequence(event: EventLines) -> None:
    """Mark a new time as a new revision (RFC 5546 §2.1.4), so that guests' apps take it."""
    present = event.named("SEQUENCE")
    value = present[0].parts[2].strip() if present else "0"
    event.write("SEQUENCE", ("", str(int(value) + 1 if value.isdecimal() else 1)))


# --- who the event is with --------------------------------------------------


def has_guests(document: str) -> bool:
    """Whether the event is with other people, whose copies a scheduling server keeps."""
    return any(event.named("ORGANIZER") or event.named("ATTENDEE") for event in _events(document))


def organized_by(document: str, addresses: Iterable[str]) -> bool:
    """Whether the event has no organizer, or one who goes by one of these addresses."""
    mine = {_mailbox(address) for address in addresses} - {""}
    organizers = [line for event in _events(document) for line in event.named("ORGANIZER")]
    return all(mine & _organizer_addresses(line) for line in organizers)


def only_some_dates(document: str, uid: str) -> bool:
    """Whether the document holds several dates of a series without the series, as for a guest
    invited to only those."""
    same = [event for event in _events(document) if str(event.component.get("uid")) == uid]
    return len(same) > 1 and all(event.named("RECURRENCE-ID") for event in same)


def only_a_server_holds(document: str) -> bool:
    """Whether the event has dates the store doesn't model: overrides or extra dates."""
    unmodelled = ("RECURRENCE-ID", "RDATE", "EXRULE")
    return any(event.named(name) for event in _events(document) for name in unmodelled)


def _events(document: str) -> list[EventLines]:
    return Document(document).events


def _organizer_addresses(line: Line) -> set[str]:
    """The addresses an ``ORGANIZER`` goes by, and that of whoever acts for them."""
    _, params, value = line.parts
    named = (param_value(params, name) for name in ("EMAIL", "SENT-BY"))
    return {_mailbox(address) for address in (value, *named) if address}


def _mailbox(value: str) -> str:
    return value.strip().lower().removeprefix("mailto:")


# --- reading the document ---------------------------------------------------


@dataclass(frozen=True)
class _Form:
    """How a property writes a moment: as a date, in UTC, or on a zone's wall clock."""

    kind: Literal["date", "utc", "wall"]
    params: str
    zone: tzinfo

    @classmethod
    def of(cls, event: EventView) -> _Form:
        if event.all_day:
            return cls("date", ";VALUE=DATE", UTC)
        if event.timezone == "UTC":
            return cls("utc", "", UTC)
        return cls("wall", f";TZID={event.timezone}", parse_zone(event.timezone))

    @property
    def exdate_params(self) -> str:
        """The parameters an ``EXDATE`` may share."""
        params = self.params
        for name in param_names(params):
            if name not in ("TZID", "VALUE"):
                params = without_param(params, name)
        return params

    def is_named(self, timezone: str) -> bool:
        key: object = getattr(self.zone, "key", "UTC" if self.zone is UTC else None)
        return key == timezone

    def value(self, moment: datetime) -> str:
        if self.kind == "date":
            return f"{moment:%Y%m%d}"
        if self.kind == "utc":
            return f"{moment.astimezone(UTC):%Y%m%dT%H%M%SZ}"
        return f"{moment.astimezone(self.zone):%Y%m%dT%H%M%S}"


def _form(event: EventLines, name: str) -> _Form:
    """The form a property of the event has now."""
    lines = event.named(name)
    if len(lines) != 1:
        raise SeriesMismatch(f"the server's copy has no readable {name}")
    _, params, value = lines[0].parts
    moment = _moment(event, name)
    if not isinstance(moment, datetime):
        return _Form("date", params, UTC)
    if value.strip().upper().endswith("Z"):
        return _Form("utc", params, UTC)
    # A floating time is read as UTC, as the import does.
    zone = named_zone(event.component.get(name), moment) or moment.tzinfo or UTC
    return _Form("wall", params, zone)


def _instant_of(event: EventLines, name: str) -> datetime:
    moment = _moment(event, name)
    if isinstance(moment, datetime):
        return as_utc(moment)
    return datetime.combine(moment, time.min, tzinfo=UTC)


def _moment(event: EventLines, name: str) -> date | datetime:
    try:
        return moment_of(event.component.get(name))
    except TypeError as exc:
        raise SeriesMismatch(f"the server's copy has no readable {name}") from exc


def _parsed(event: EventLines) -> ParsedEvent:
    try:
        return parse_event(event.component)
    except (ValueError, TypeError, AttributeError) as exc:
        raise SeriesMismatch("the server's copy can't be read") from exc


def _exdates(master: EventLines, form: _Form) -> list[str]:
    return exdate_stamps(master.component, form.kind == "date")


def _series(event: ParsedEvent | EventView) -> Series | None:
    if not event.rrule:
        return None
    return Series(event.starts_at, event.timezone, event.all_day, canonical_rrule(event.rrule))
