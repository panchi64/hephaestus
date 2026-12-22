"""Editing an event in a server's own calendar document, leaving the rest byte for byte.

Writing our export over a server's object would drop what the store doesn't model: attendees,
alarms, attachments, the server's own fields. So only the lines a change is about are written
(`ics_document.py`), and a change the document can't take safely is refused with a reason.

The dates changed on their own follow the series by the rules of `overrides.py`. One date is
changed by `ics_dates.py`.
"""

from __future__ import annotations

import re
from datetime import UTC

from services.calendar.cancellations import Series, carry_cancellations, counterparts
from services.calendar.ics import ParsedEvent, is_cancelled, read_override
from services.calendar.ics_dates import refuse_range
from services.calendar.ics_document import Document, EventLines, SeriesMismatch
from services.calendar.ics_lines import (
    Form,
    exdates_of,
    form_of,
    parsed,
    raise_sequence,
    set_text,
    set_times,
    stamp,
    text_of,
)
from services.calendar.overrides import follow_schedule, plain, refuse_loss
from services.calendar.recurrence import cancelled_instants, normalize_rrule, parse_zone
from services.calendar.schedule import schedule_of, series_of, times_of
from services.calendar.views import EventView, Override


def with_edits(
    document: str, uid: str, before: EventView, after: EventView, *, drop_dates: bool = False
) -> str | None:
    """The document with the difference between two states of the stored event applied.

    A text is written only when the edit changed it. Start, end, zone, all-day and rule are
    one thing: an edit to any of them writes all, as ``after`` has them.

    Args:
        document: The server's object, holding the event and any overrides.
        uid: The event's ``UID``.
        before: The stored event before the edit.
        after: The stored event after it.
        drop_dates: Whether overrides that the new schedule has no place for may go.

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
        if plain(old) != plain(new):
            _set_shared_text(name, new, master, overrides)
    if schedule_of(before) != schedule_of(after):
        _reschedule(doc, master, overrides, after, drop_dates=drop_dates)

    if not doc.changed:
        return None
    stamp([event for event in (master, *overrides) if event.changed] or [master])
    return doc.render()


def schedule_in(document: str, uid: str) -> tuple[object, ...]:
    """When the event in a server's document happens, as `schedule_of` gives it."""
    return schedule_of(parsed(Document(document).series(uid)[0]))


def _set_shared_text(
    name: str, text: str | None, master: EventLines, overrides: list[EventLines]
) -> None:
    shared = text_of(master, name)
    if shared == plain(text):
        return
    for event in (master, *(each for each in overrides if text_of(each, name) == shared)):
        set_text(event, name, text)


def _reschedule(
    doc: Document,
    master: EventLines,
    overrides: list[EventLines],
    after: EventView,
    *,
    drop_dates: bool,
) -> None:
    present = parsed(master)
    if schedule_of(present) == schedule_of(after):
        return
    old_form = form_of(master, "DTSTART")
    kept_form = (present.timezone, present.all_day) == (after.timezone, after.all_day)
    form = None if kept_form else Form.of(after)
    _refuse_unsafe(master, overrides, present, old_form)

    old, new = series_of(present), series_of(after)
    if new is not None and old != new:
        first = next(new.starts(), None)
        if first is None or first.astimezone(UTC) != after.starts_at:
            raise SeriesMismatch(
                "the new start isn't one of the dates the series repeats on, so change how it "
                + "repeats too"
            )
    cancelled = exdates_of(master, old_form)
    if overrides:
        _move_overrides(overrides, cancelled, present, after, form, drop=drop_dates)
    if old is not None and old != new:
        carried = carry_cancellations(cancelled, old, new) if new else []
        if form is not None or cancelled_instants(carried) != cancelled_instants(cancelled):
            _write_exdates(master, carried, new, form or old_form)
    set_times(master, after.starts_at, after.ends_at, form)
    if form is not None or schedule_of(present)[-1] != schedule_of(after)[-1]:
        rule = _rule_text(after.rrule, after, present) if after.rrule else None
        master.write("RRULE", *([("", rule)] if rule else []))
    if form is not None and form.kind == "wall":
        doc.add_timezone(after.timezone, after.starts_at.date())
    for event in (master, *overrides):
        if event.changed:
            raise_sequence(event)


def _refuse_unsafe(
    master: EventLines, overrides: list[EventLines], present: ParsedEvent, form: Form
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
    if written != len(exdates_of(master, form)):
        raise SeriesMismatch("the series cancels dates in a form Hephaestus can't carry over")
    for override in overrides:
        refuse_range(override)


def _write_exdates(master: EventLines, stamps: list[str], new: Series | None, form: Form) -> None:
    gone = cancelled_instants(stamps)
    # Matched to themselves, for the occurrences' own wall-clock times.
    starts = counterparts(gone, new, new).values() if new is not None else ()
    master.write("EXDATE", *((form.shared_params, form.value(start)) for start in sorted(starts)))


def _move_overrides(
    overrides: list[EventLines],
    exdates: list[str],
    present: ParsedEvent,
    after: EventView,
    form: Form | None,
    *,
    drop: bool,
) -> None:
    """Point each override at the occurrence that stands for its own, and move along those
    that were never moved. ``form`` is how moments are written now, if that changes."""
    dates = [_override_in(event, present) for event in overrides]
    cancelled = cancelled_instants(exdates) | {
        date.original_start
        for event, date in zip(overrides, dates, strict=True)
        if is_cancelled(event.component)
    }
    try:
        followed = follow_schedule(dates, cancelled, present, after)
        if not drop:
            refuse_loss(dates, followed, cancelled, present)
    except ValueError as exc:
        raise SeriesMismatch(str(exc)) from exc
    for event, date, now in zip(overrides, dates, followed, strict=True):
        if now is None:
            event.remove()
            continue
        at = form or form_of(event, "RECURRENCE-ID")
        event.write("RECURRENCE-ID", (at.params, at.value(now.start)))
        if times_of(date) != times_of(now.override):
            starts_at = now.start if now.moved_along else now.override.starts_at
            set_times(event, starts_at, now.override.ends_at, form if now.moved_along else None)


def _override_in(event: EventLines, series: ParsedEvent) -> Override:
    try:
        return read_override(event.component, series)
    except (ValueError, TypeError, AttributeError) as exc:
        raise SeriesMismatch("the server's copy can't be read") from exc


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
