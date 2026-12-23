"""Editing an event in a server's own calendar document, leaving the rest byte for byte.

Writing our export over a server's object would drop what the store doesn't model: attendees,
alarms, attachments, the server's own fields. So only the lines a change is about are written
(`ics_document.py`), and a change the document can't take safely is refused with a reason.

The dates changed on their own follow the series by the rules of `overrides.py`. One date is
changed by `ics_dates.py`.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import UTC, datetime

from services.calendar.cancellations import Series, carry_cancellations, counterparts
from services.calendar.ics import ParsedEvent, is_cancelled, read_override
from services.calendar.ics_dates import UNCLEAR_CANCELLATIONS, refuse_range, with_date
from services.calendar.ics_document import (
    Document,
    EventLines,
    SeriesMismatch,
    as_document,
    editable,
    param_names,
)
from services.calendar.ics_lines import (
    Form,
    form_of,
    parsed,
    raise_sequence,
    set_text,
    set_times,
    stamp,
    text_of,
)
from services.calendar.ics_moments import OriginalStarts
from services.calendar.occurrences import lone_date
from services.calendar.overrides import follow_schedule, plain, refuse_loss
from services.calendar.recurrence import cancelled_instants, parse_zone
from services.calendar.rules import normalize_rrule
from services.calendar.schedule import schedule_of, series_of, times_of
from services.calendar.views import EventView, Override


def with_edits(
    document: Document | str,
    uid: str,
    before: EventView,
    after: EventView,
    *,
    drop_dates: Collection[datetime] = (),
) -> str | None:
    """The document with the difference between two states of the stored event applied.

    A text is written only when the edit changed it. Start, end, zone, all-day and rule are
    one thing: an edit to any of them writes all, as ``after`` has them.

    Args:
        document: The server's object, holding the event and any overrides.
        uid: The event's ``UID``.
        before: The stored event before the edit.
        after: The stored event after it.
        drop_dates: The original starts of the overrides that a new schedule may lose.

    Returns:
        The changed document, or ``None`` when it already says all of it.

    Raises:
        SeriesMismatch: The document has no such event, or can't take the change safely.
        ChangedDatesLost: The new schedule has no place for other overrides in the document.
    """
    doc = editable(document)
    only, was = doc.only_date(uid), lone_date(before)
    if only is not None and was is not None:
        date = lone_date(after)
        if date is not None:
            return with_date(document, uid, was, date)
        # It gets a rule of its own, which a date of another series can't have.
        only.write("RECURRENCE-ID")
        master, overrides = only, list[EventLines]()
    else:
        master, overrides = doc.series(uid)
    texts = (
        ("SUMMARY", (was or before).title, after.title),
        ("DESCRIPTION", (was or before).description, after.description),
        ("LOCATION", (was or before).location, after.location),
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


def schedule_in(document: Document | str, uid: str) -> tuple[object, ...]:
    """When the event in a server's document happens, as `schedule_of` gives it."""
    return schedule_of(parsed(as_document(document).series(uid)[0]))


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
    drop_dates: Collection[datetime],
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
    cancelled = present.exdates
    if overrides:
        _move_overrides(overrides, cancelled, present, after, form, old_form, drop=drop_dates)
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
    if present.unread_exdates:
        raise SeriesMismatch(UNCLEAR_CANCELLATIONS)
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
    old_form: Form,
    *,
    drop: Collection[datetime],
) -> None:
    """Point each override at the occurrence that stands for its own, and move along those
    that were never moved. ``form`` is how moments are written now, if that changes, and
    ``old_form`` how the series wrote its start until now."""
    starts = OriginalStarts(present)
    dates = [_override_in(event, present, starts) for event in overrides]
    cancelled = cancelled_instants(exdates) | {
        date.original_start
        for event, date in zip(overrides, dates, strict=True)
        if is_cancelled(event.component)
    }
    try:
        followed = follow_schedule(dates, cancelled, present, after)
    except ValueError as exc:
        raise SeriesMismatch(str(exc)) from exc
    refuse_loss(dates, followed, cancelled, present, drop)
    for event, date, now in zip(overrides, dates, followed, strict=True):
        if now is None:
            event.remove()
            continue
        at = form or form_of(event, "RECURRENCE-ID")
        params = at.params
        if at.kind == "wall" and "TZID" not in param_names(params):
            # Without a zone it doesn't say on which clock it is.
            at, params = old_form, old_form.shared_params
        event.write("RECURRENCE-ID", (params, at.value(now.start)))
        if times_of(date) != times_of(now.override):
            starts_at = now.start if now.moved_along else now.override.starts_at
            set_times(event, starts_at, now.override.ends_at, form if now.moved_along else None)


def _override_in(event: EventLines, series: ParsedEvent, starts: OriginalStarts) -> Override:
    try:
        return read_override(event.component, series, starts)
    except ValueError as exc:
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
