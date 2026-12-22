"""Changing or cancelling one date of a series in a server's own document.

A changed date is an override: a copy of the series' ``VEVENT`` for one occurrence, named by a
``RECURRENCE-ID``. It starts as a copy of the lines, so it keeps the guests, alarms and
whatever else the series has that the store doesn't model.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from icalendar.prop import vRecur, vText

from core.serde import as_utc
from services.calendar.ics import changes_later_dates, is_cancelled, moment_of
from services.calendar.ics_document import Document, EventLines, SeriesMismatch
from services.calendar.ics_lines import (
    IN_UTC,
    Form,
    exdates_of,
    form_of,
    instant_of,
    parsed,
    raise_sequence,
    set_text,
    set_times,
    stamp,
    text_of,
)
from services.calendar.overrides import plain
from services.calendar.recurrence import cancelled_instants, parse_rule
from services.calendar.schedule import times_of
from services.calendar.views import Override

_DAY = timedelta(days=1)
# What says how a series repeats, which one date of it doesn't.
_REPETITION = {"RRULE", "RDATE", "EXDATE", "EXRULE"}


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
    form = form_of(master, "DTSTART")
    wall, replaced = _find(master, overrides, form, as_utc(start))
    already = as_utc(start) in cancelled_instants(exdates_of(master, form))
    if already and not replaced:
        return None
    for override in replaced:
        override.remove()
    if not already:
        master.add("EXDATE", form.shared_params, form.value(wall))
    return doc.render()


def with_date(document: str, uid: str, before: Override, after: Override) -> str | None:
    """The document with the difference between two states of one date applied to its override,
    which is made first when the date has none.

    Returns:
        The changed document, or ``None`` when it already says all of it.

    Raises:
        SeriesMismatch: The document has no such series or date.
    """
    doc = Document(document)
    master, overrides = doc.series(uid)
    form = form_of(master, "DTSTART")
    wall, found = _find(master, overrides, form, after.original_start)
    exdates = cancelled_instants(exdates_of(master, form))
    if after.original_start in exdates or any(is_cancelled(each.component) for each in found):
        raise SeriesMismatch("that date was deleted from the series on the server")
    added = not found
    if added:
        doc.add_event(_copy_for(master, form, wall))
        # Read again, so that the copy is held as any other event is.
        doc = Document(doc.render())
        master, overrides = doc.series(uid)
        _, found = _find(master, overrides, form, after.original_start)

    for override in found:
        _apply(doc, override, before, after)
    if not added and not doc.changed:
        return None
    stamp(found if added else [event for event in found if event.changed])
    return doc.render()


def _apply(doc: Document, override: EventLines, before: Override, after: Override) -> None:
    texts = (
        ("SUMMARY", before.title, after.title),
        ("DESCRIPTION", before.description, after.description),
        ("LOCATION", before.location, after.location),
    )
    for name, old, new in texts:
        if plain(old) != plain(new) and text_of(override, name) != plain(new):
            set_text(override, name, new)
    present = parsed(override)
    if times_of(before) == times_of(after) or times_of(present) == times_of(after):
        return
    kept = times_of(present)[2:] == times_of(after)[2:]
    form = None if kept else Form.of(after)
    # The series' own zone can be one that only its document names, which `after` can't tell.
    if not (form or form_of(override, "DTSTART")).can_say(after.starts_at):
        form = IN_UTC
    set_times(override, after.starts_at, after.ends_at, form)
    if form is not None and form.kind == "wall":
        doc.add_timezone(after.timezone, after.starts_at.date())
    raise_sequence(override)


def _copy_for(master: EventLines, form: Form, wall: datetime) -> EventLines:
    """The series' own lines as an override of its occurrence at ``wall``, unchanged so far."""
    copy = master.copy_without(_REPETITION)
    copy.write("RECURRENCE-ID", (form.shared_params, form.value(wall)), after="UID")
    present = parsed(master)
    set_times(copy, wall, wall.astimezone(UTC) + (present.ends_at - present.starts_at), None)
    return copy


def _find(
    master: EventLines, overrides: list[EventLines], form: Form, start: datetime
) -> tuple[datetime, list[EventLines]]:
    """The occurrence at ``start`` on the series' own clock, and the overrides it has. An
    override can also be of a date that isn't one of the rule's."""
    try:
        wall = _occurrence(master, form, start)
    except SeriesMismatch:
        wall = start.astimezone(form.zone)
        found = [override for override in overrides if _is_for(override, wall)]
        if not found:
            raise
        return wall, found
    return wall, [override for override in overrides if _is_for(override, wall)]


def _occurrence(master: EventLines, form: Form, start: datetime) -> datetime:
    """The series' occurrence at ``start``, on its own clock. Read back from the rule, so one
    in an hour the clocks skip keeps its own time."""
    rrule = master.component.get("rrule")
    if not isinstance(rrule, vRecur | vText):
        raise SeriesMismatch("the event doesn't repeat on the server")
    dtstart = instant_of(master, "DTSTART").astimezone(form.zone)
    try:
        rule = parse_rule(rrule.to_ical().decode(), dtstart, all_day=form.kind == "date")
    except ValueError as exc:
        raise SeriesMismatch("the server's copy repeats by a rule that can't be read") from exc
    for wall in rule.between(start - _DAY, start + _DAY, inc=True):
        if wall.astimezone(UTC) == start:
            return wall
    raise SeriesMismatch("the series on the server has no occurrence at that time")


def _is_for(override: EventLines, wall: datetime) -> bool:
    """Whether an override is the one for the occurrence at ``wall``."""
    refuse_range(override)
    try:
        moment: date | datetime = moment_of(override.component.get("recurrence-id"))
    except TypeError:
        return False
    if isinstance(moment, datetime):
        return as_utc(moment) == wall.astimezone(UTC)
    return moment == wall.date()


def refuse_range(override: EventLines) -> None:
    if changes_later_dates(override.component):
        raise SeriesMismatch("the series on the server changes partway, from one date on")
