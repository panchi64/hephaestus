"""An event as an edit would leave it. Pure: nothing here is stored, and its cancellations are left
to `cancellations.py`."""

from __future__ import annotations

from dataclasses import replace

from services.calendar.cancellations import Series, carry_until
from services.calendar.occurrences import edited_date, lone_date
from services.calendar.overrides import carry_overrides
from services.calendar.recurrence import parse_zone
from services.calendar.rules import canonical_rrule, following_start
from services.calendar.schedule import normalize_span, validated_rrule
from services.calendar.views import EventEdit, EventView, Override


def previewed(event: EventView, edit: EventEdit) -> EventView:
    """The event with an edit applied, its changed dates following it. An event that holds one
    date of a series that isn't here has the edit made to that date."""
    date = lone_date(event)
    if date is None:
        after = edited(event, edit)
        agreed = edit.get("drop_changed_dates", ())
        return replace(after, overrides=carry_overrides(event, after, drop=agreed))
    options = ("clear_rrule", "drop_changed_dates")
    if all(value is None for name, value in edit.items() if name not in options):
        return event
    if edit.get("rrule") and not edit.get("clear_rrule"):
        # It repeats by its own rule now, so it no longer stands for a date of another series.
        alone = replace(
            _with_texts_of(event, date),
            starts_at=date.starts_at,
            ends_at=date.ends_at,
            timezone=date.timezone,
            all_day=date.all_day,
            overrides=(),
        )
        return edited(alone, edit)
    changed = edited_date(date, edit)
    return replace(_with_texts_of(event, changed), overrides=(changed,))


def edited(event: EventView, edit: EventEdit) -> EventView:
    """The event with an edit applied to its own fields.

    Timing fields are re-normalized **together** — moving an event's start without its
    end, or flipping ``all_day``, changes what the other fields mean, so the effective
    span is recomputed from the merged values rather than patched field by field.
    """
    title = edit.get("title")
    if title is not None and not title.strip():
        raise ValueError("event title must not be empty")
    switched = edit.get("all_day")
    all_day = event.all_day if switched is None else switched
    start, end, zone = normalize_span(
        edit.get("starts_at") or event.starts_at,
        edit.get("ends_at") or event.ends_at,
        edit.get("timezone") or event.timezone,
        all_day,
    )
    given = edit.get("rrule") or event.rrule
    unmoved = (start, zone, all_day) == (event.starts_at, event.timezone, event.all_day)
    if edit.get("clear_rrule") or given is None:
        rrule = None
    elif unmoved and canonical_rrule(given) == event.rrule:
        # Taken once, it isn't held against an edit of something else.
        rrule = event.rrule
    else:
        if event.rrule and not edit.get("rrule"):
            followed = following_start(
                event.rrule,
                event.starts_at.astimezone(parse_zone(event.timezone)),
                start.astimezone(parse_zone(zone)),
            )
            given = carry_until(
                Series(event.starts_at, event.timezone, event.all_day, event.rrule),
                Series(start, zone, all_day, followed),
            )
        rrule = validated_rrule(given, start, zone, all_day)
    description, location = edit.get("description"), edit.get("location")
    return replace(
        event,
        title=event.title if title is None else title.strip(),
        description=event.description if description is None else description or None,
        location=event.location if location is None else location or None,
        starts_at=start,
        ends_at=end,
        timezone=zone,
        all_day=all_day,
        rrule=rrule,
    )


def edit_to(after: EventView) -> EventEdit:
    """The edit that gives any event the own fields of ``after``."""
    return EventEdit(
        title=after.title,
        description=after.description or "",
        location=after.location or "",
        starts_at=after.starts_at,
        ends_at=after.ends_at,
        timezone=after.timezone,
        all_day=after.all_day,
        rrule=after.rrule,
        clear_rrule=after.rrule is None,
    )


def _with_texts_of(event: EventView, date: Override) -> EventView:
    return replace(event, title=date.title, description=date.description, location=date.location)
