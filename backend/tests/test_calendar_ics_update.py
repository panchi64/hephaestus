"""Applying an edit to a server's own document, and leaving the rest of it alone."""

from __future__ import annotations

import random
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from services.calendar.cancellations import Series, carry_cancellations, counterparts
from services.calendar.ics import parse_ics
from services.calendar.ics_document import Document, SeriesMismatch
from services.calendar.ics_edit import with_edits
from services.calendar.ics_guests import has_guests, only_a_server_holds, organized_by
from services.calendar.overrides import ChangedDatesLost, carry_overrides, plain
from services.calendar.recurrence import cancelled_instants
from services.calendar.rules import canonical_rrule, following_start
from services.calendar.views import EventView, Override

UID = "s@remote"
MADRID = ZoneInfo("Europe/Madrid")


def _document(*lines: str, more: str = "") -> str:
    event = "".join(f"{line}\n" for line in ("BEGIN:VEVENT", f"UID:{UID}", *lines, "END:VEVENT"))
    return f"BEGIN:VCALENDAR\nVERSION:2.0\n{event}{more}END:VCALENDAR\n".replace("\n", "\r\n")


def _override(day: int, *lines: str) -> str:
    named = f"RECURRENCE-ID;TZID=Europe/Madrid:202606{day:02d}T090000"
    event = ("BEGIN:VEVENT", f"UID:{UID}", named, *lines, "END:VEVENT")
    return "".join(f"{line}\n" for line in event)


def _stored(document: str) -> EventView:
    """The event a sync would have stored from a document."""
    entry = next(e for e in parse_ics(document) if e.uid == UID)
    return EventView(
        id="e",
        calendar_id="c",
        uid=UID,
        title=entry.title,
        description=entry.description,
        location=entry.location,
        starts_at=entry.starts_at,
        ends_at=entry.ends_at,
        timezone=entry.timezone,
        all_day=entry.all_day,
        rrule=canonical_rrule(entry.rrule) if entry.rrule else None,
        exdates=entry.exdates,
        overrides=entry.overrides,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        updated_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def _madrid(day: int, hour: int = 9, minute: int = 0) -> datetime:
    return datetime(2026, 6, day, hour, minute, tzinfo=MADRID).astimezone(UTC)


def _edited(document: str, after: EventView) -> str:
    changed = with_edits(document, UID, _stored(document), after)
    assert changed is not None
    assert with_edits(changed, UID, _stored(document), after) is None, "a second try writes nothing"
    return changed


START = "DTSTART;TZID=Europe/Madrid:20260601T090000"
END = "DTEND;TZID=Europe/Madrid:20260601T091500"
DAILY = (START, END, "RRULE:FREQ=DAILY")


def test_a_text_is_escaped_folded_and_keeps_its_parameters():
    document = _document(
        "SUMMARY;LANGUAGE=es:Old",
        'LOCATION;ALTREP="http://x.example/a,b;c":Room 1',
        "X-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-TITLE=Room 1:geo:1,2",
        START,
    )
    title = "Réunion; a, b \\ c " + "ñ" * 60
    changed = _edited(document, replace(_stored(document), title=title, location="Room\n2"))
    assert _stored(changed).title == title
    assert "\r\nSUMMARY;LANGUAGE=es:Réunion\\; a\\, b \\\\ c" in changed
    assert "\r\nLOCATION:Room\\n2\r\n" in changed
    assert "STRUCTURED-LOCATION" not in changed
    assert all(len(line.encode()) <= 75 for line in changed.split("\r\n"))
    assert "SEQUENCE" not in changed


def test_a_cleared_text_goes_and_a_new_one_is_added():
    document = _document("SUMMARY:A", START, "LOCATION:Room")
    after = replace(_stored(document), location=None, description="Notes")
    changed = _edited(document, after)
    assert "LOCATION" not in changed
    assert "\r\nDESCRIPTION:Notes\r\n" in changed


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        ((START, END), ("DTEND;TZID=Europe/Madrid:20260601T113000",)),
        ((START, "DURATION:PT15M"), ("DURATION:PT30M",)),
        ((START,), ("DTEND;TZID=Europe/Madrid:20260601T113000",)),
        # A flight lands in its own zone.
        (
            (START, "DTEND;TZID=Europe/London:20260601T100000"),
            ("DTEND;TZID=Europe/London:20260601T103000",),
        ),
    ],
)
def test_the_end_is_written_in_the_form_it_has(lines: tuple[str, ...], expected: tuple[str, ...]):
    document = _document("SUMMARY:A", *lines, "SEQUENCE:4")
    after = replace(_stored(document), starts_at=_madrid(1, 11), ends_at=_madrid(1, 11, 30))
    changed = _edited(document, after)
    for line in ("DTSTART;TZID=Europe/Madrid:20260601T110000", "SEQUENCE:5", *expected):
        assert f"\r\n{line}\r\n" in changed
    assert ("DTEND" in changed) != ("DURATION" in changed)


def test_an_unchanged_duration_stays():
    document = _document("SUMMARY:A", START, "DURATION:P0DT0H15M0S")
    after = replace(_stored(document), starts_at=_madrid(2), ends_at=_madrid(2, 9, 15))
    assert "DURATION:P0DT0H15M0S" in _edited(document, after)


def test_a_new_zone_is_defined_in_the_document():
    document = _document("SUMMARY:A", *DAILY, "EXDATE;TZID=Europe/Madrid:20260603T090000")
    zone = ZoneInfo("America/New_York")
    start = datetime(2026, 6, 1, 9, tzinfo=zone).astimezone(UTC)
    after = replace(
        _stored(document),
        timezone="America/New_York",
        starts_at=start,
        ends_at=start + timedelta(minutes=15),
    )
    changed = _edited(document, after)
    assert changed.count("TZID:America/New_York") == 1
    assert changed.index("BEGIN:VTIMEZONE") < changed.index("BEGIN:VEVENT")
    assert "DTSTART;TZID=America/New_York:20260601T090000" in changed
    assert "EXDATE;TZID=America/New_York:20260603T090000" in changed
    again = _edited(changed, replace(after, timezone="Europe/Madrid"))
    assert again.count("BEGIN:VTIMEZONE") == 2


def test_an_all_day_switch_writes_dates_everywhere():
    document = _document(
        "SUMMARY:A",
        *(START, "DURATION:PT15M", "RRULE:FREQ=DAILY;UNTIL=20260630T070000Z"),
        "EXDATE;TZID=Europe/Madrid:20260603T090000",
        more=_override(4, "SUMMARY:B", START.replace("0601", "0604"), "DURATION:PT15M"),
    )
    day = datetime(2026, 6, 1, tzinfo=UTC)
    after = replace(
        _stored(document),
        all_day=True,
        timezone="UTC",
        starts_at=day,
        ends_at=day + timedelta(days=1),
    )
    changed = _edited(document, after)
    for line in (
        "DTSTART;VALUE=DATE:20260601",
        "DURATION:P1D",
        "EXDATE;VALUE=DATE:20260603",
        "RECURRENCE-ID;VALUE=DATE:20260604",
        "DTSTART;VALUE=DATE:20260604",
    ):
        assert f"\r\n{line}\r\n" in changed
    assert "UNTIL=20260630\r\n" in changed
    assert "T090000" not in changed


def test_an_override_follows_what_it_shares_with_its_series():
    document = _document(
        "SUMMARY:Standup",
        *DAILY,
        more=_override(3, "SUMMARY:Standup", "DTSTART;TZID=Europe/Madrid:20260603T090000",
                       "DTEND;TZID=Europe/Madrid:20260603T091500", "ATTENDEE:mailto:a@x.example")
        + _override(4, "SUMMARY:Review", "DTSTART;TZID=Europe/Madrid:20260604T150000",
                    "DTEND;TZID=Europe/Madrid:20260604T160000"),
    )  # fmt: skip
    after = replace(
        _stored(document), title="Daily", starts_at=_madrid(1, 10), ends_at=_madrid(1, 10, 30)
    )
    _, same, own = _edited(document, after).split("BEGIN:VEVENT")[1:]
    assert "SUMMARY:Daily" in same and "RECURRENCE-ID;TZID=Europe/Madrid:20260603T100000" in same
    assert "DTSTART;TZID=Europe/Madrid:20260603T100000" in same
    assert "DTEND;TZID=Europe/Madrid:20260603T103000" in same
    assert "SUMMARY:Review" in own and "RECURRENCE-ID;TZID=Europe/Madrid:20260604T100000" in own
    assert "DTSTART;TZID=Europe/Madrid:20260604T150000" in own


def test_an_override_whose_occurrence_is_gone_goes_too():
    override = _override(3, "SUMMARY:B", "DTSTART;TZID=Europe/Madrid:20260603T150000")
    document = _document("SUMMARY:A", *DAILY, more=override)
    before = _stored(document)
    later = replace(before, starts_at=_madrid(10), ends_at=_madrid(10, 9, 15))
    single = replace(before, rrule=None)
    for after in (later, single):
        with pytest.raises(ChangedDatesLost, match="no place for .*Jun 3, 2026") as refused:
            _ = with_edits(document, UID, before, after, drop_dates=[_madrid(4)])
        assert [date.original_start for date in refused.value.dates] == [_madrid(3)]
        changed = with_edits(document, UID, before, after, drop_dates=[_madrid(3)])
        assert changed is not None and "RECURRENCE-ID" not in changed
        assert ("RRULE" in changed) is (after is later)

    # One that is cancelled doesn't show, so it stands in no edit's way.
    cancelled = document.replace("SUMMARY:B", "SUMMARY:B\r\nSTATUS:CANCELLED")
    assert "RECURRENCE-ID" not in _edited(cancelled, later)


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        (_document(*DAILY, "RDATE;TZID=Europe/Madrid:20260601T200000"), "extra dates"),
        (_document(START, END, "RDATE;TZID=Europe/Madrid:20260608T090000"), "extra dates"),
        (_document(START, END, more=_override(8, START.replace("0601", "0608"))), "extra dates"),
        (_document(*DAILY, 'RDATE;X-P="open;TZID=Europe/Madrid:20260601T200000'), "extra dates"),
        (
            _document(*DAILY, more=_override(3, START).replace("ID;", "ID;RANGE=THISANDFUTURE;")),
            "changes partway",
        ),
        (_document(*DAILY, more=_override(3, START).replace("T090000", "T093000", 1)), "a date"),
        (_document(START, END, "RRULE:FREQ=WEEKLY;BYDAY=MO,WE"), "isn't one of the dates"),
        (_document(START.replace("Europe/Madrid", "Mine"), "RRULE:FREQ=DAILY"), None),
    ],
)
def test_a_schedule_that_cannot_be_carried_over_is_refused(document: str, reason: str | None):
    before = _stored(document)
    shift = timedelta(days=1, hours=1)
    after = replace(before, starts_at=before.starts_at + shift, ends_at=before.ends_at + shift)
    if reason is None:
        assert with_edits(document, UID, before, after) is not None
        return
    with pytest.raises(SeriesMismatch, match=reason):
        _ = with_edits(document, UID, before, after)
    # Its text is still free to change.
    assert "SUMMARY:New" in _edited(document, replace(before, title="New"))


def test_a_series_in_a_zone_only_the_document_defines_is_refused():
    zone = """BEGIN:VTIMEZONE
TZID:Mine
BEGIN:STANDARD
DTSTART:19700101T000000
TZOFFSETFROM:+0300
TZOFFSETTO:+0300
END:STANDARD
END:VTIMEZONE
"""
    document = _document("DTSTART;TZID=Mine:20260601T090000", "RRULE:FREQ=DAILY", more=zone)
    before = _stored(document)
    with pytest.raises(SeriesMismatch, match="time zone"):
        _ = with_edits(document, UID, before, replace(before, starts_at=_madrid(1, 15)))


@pytest.mark.parametrize(
    ("lines", "address", "mine"),
    [
        ((), "", True),
        (("ORGANIZER:mailto:me@x.example",), "MAILTO:Me@x.example", True),
        (("ORGANIZER:/principals/42/",), "/principals/42/", True),
        (("ORGANIZER:mailto:ME@x.example",), "me@x.example", True),
        (("ORGANIZER;EMAIL=me@x.example:/principals/42/",), "me@x.example", True),
        (('ORGANIZER;SENT-BY="mailto:me@x.example":mailto:b@x.example',), "me@x.example", True),
        (("ORGANIZER:mailto:b@x.example", "ATTENDEE:mailto:me@x.example"), "me@x.example", False),
        (("ORGANIZER:mailto:b@x.example",), "operator", False),
        (("ORGANIZER:mailto:b@x.example",), "", False),
        (("ORGANIZER:mailto:",), "", False),
        (('ORGANIZER;CN="Ana:mailto:me@x.example',), "me@x.example", False),
        (('ATTENDEE;CN="Ana:mailto:ana@x.example',), "me@x.example", True),
    ],
)
def test_whose_event_it_is(lines: tuple[str, ...], address: str, mine: bool):
    document = _document(START, *lines)
    assert organized_by(document, ["other@x.example", address]) is mine
    assert has_guests(document) is bool(lines)
    assert not only_a_server_holds(document)


# --- any document, any edit -------------------------------------------------

#: What an edit may write in an event; every other line must come through as it was.
_TEXTS = {"SUMMARY", "DESCRIPTION", "LOCATION", "X-ALT-DESC", "DTSTAMP", "LAST-MODIFIED"}
_TIMES = {"DTSTART", "DTEND", "DURATION", "RRULE", "EXDATE", "RECURRENCE-ID", "SEQUENCE"}

_UNMODELLED = [
    "ATTENDEE;CN=\"Doe, Ana: x;y\";PARTSTAT=ACCEPTED:mailto:ana@x.example",
    "ORGANIZER:mailto:me@x.example",
    "ATTACH;FMTTYPE=text/plain;ENCODING=BASE64;VALUE=BINARY:" + "QUJD\r\n " * 5 + "QUJD",
    "CATEGORIES:A,B\\, C",
    "X-VENDOR-NOTE;X-P=\"a;b\":SUMMARY:not a title",
    "COMMENT:with a\u2028separator",
    "BROKEN LINE WITHOUT A COLON",
    "TRANSP:OPAQUE",
    "BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:Ring\r\nSUMMARY:Alarm\r\nTRIGGER:-PT5M\r\nEND:VALARM",
]  # fmt: skip


def _random_document(rng: random.Random) -> str:
    zone = rng.choice(["Europe/Madrid", "America/New_York"])
    form = rng.choice(["zoned", "utc", "date"])
    start = datetime(2026, rng.randint(1, 10), rng.randint(1, 28), rng.randint(5, 20), tzinfo=UTC)

    def stamp(name: str, at: datetime) -> str:
        if form == "date":
            return f"{name};VALUE=DATE:{at:%Y%m%d}"
        if form == "utc":
            return f"{name}:{at:%Y%m%dT%H%M%SZ}"
        return f"{name};TZID={zone}:{at:%Y%m%dT%H%M%S}"

    length = timedelta(days=rng.randint(1, 3)) if form == "date" else timedelta(minutes=45)
    ends = rng.choice(["end", "duration", "none"])

    def times(at: datetime) -> list[str]:
        lines = [stamp("DTSTART", at)]
        if ends == "end":
            lines.append(stamp("DTEND", at + length))
        if ends == "duration":
            lines.append(f"DURATION:P{length.days}D" if form == "date" else "DURATION:PT45M")
        return lines

    def event(lines: list[str]) -> str:
        lines = [f"UID:{UID}", *lines, *rng.sample(_UNMODELLED, rng.randint(0, 5))]
        rng.shuffle(lines)
        return "\r\n".join(["BEGIN:VEVENT", *lines, "END:VEVENT", ""])

    texts = ["SUMMARY:Old title", "DESCRIPTION:Old\\, notes", "X-ALT-DESC:<p>Old</p>"]
    texts += ["DTSTAMP:20260101T000000Z", "LOCATION:Old room", "SEQUENCE:2"]
    master = [*times(start), "SUMMARY:Old title", *rng.sample(texts[1:], 3)]
    overrides = ""
    if rng.random() < 0.7:
        master.append(rng.choice(["RRULE:FREQ=DAILY", "RRULE:FREQ=DAILY;COUNT=30"]))
        days = rng.sample(range(1, 20), 4)
        master.append(stamp("EXDATE", start + timedelta(days=days[0])))
        for day in days[1 : rng.randint(1, 4)]:
            at = start + timedelta(days=day)
            moved = at + rng.choice([timedelta(0), timedelta(days=1)])
            title = rng.choice(["SUMMARY:Old title", "SUMMARY:Special"])
            overrides += event([stamp("RECURRENCE-ID", at), *times(moved), title])
    return f"BEGIN:VCALENDAR\r\nX-A:1\r\n{event(master)}{overrides}X-B:2\r\nEND:VCALENDAR\r\n"


def _random_edit(rng: random.Random, before: EventView) -> EventView:
    after = before
    if rng.random() < 0.5:
        after = replace(after, title=rng.choice(["New; title", "É" * 70]))
    if rng.random() < 0.3:
        after = replace(after, description=rng.choice([None, "New,\nnotes"]))
    if rng.random() < 0.3:
        after = replace(after, location=rng.choice([None, "Room 2"]))
    if rng.random() < 0.6:
        shift = timedelta(days=rng.choice([0, 1, 7, -3]))
        if not before.all_day:
            shift += timedelta(minutes=rng.choice([0, 30, -200]))
            after = replace(after, timezone=rng.choice([before.timezone, "Europe/Lisbon"]))
        longer = timedelta(days=rng.choice([0, 0, 1]))
        after = replace(
            after, starts_at=before.starts_at + shift, ends_at=before.ends_at + shift + longer
        )
        if rng.random() < 0.2:
            after = replace(after, rrule=rng.choice([None, "FREQ=WEEKLY", "FREQ=DAILY"]))
    return after


def _logical(document: str) -> list[tuple[str, str, int | None]]:
    """Each line's name and raw text, with the event it is directly in."""
    stack: list[str] = []
    found: list[tuple[str, str, int | None]] = []
    events = -1
    for match in re.finditer(r"[^\n]*\n(?:[ \t][^\n]*\n)*", document):
        text = match.group()
        name = re.split(r"[;:]", text.strip(), maxsplit=1)[0].upper()
        value = text.strip().rpartition(":")[2]
        if name == "BEGIN":
            stack.append(value)
            events += value == "VEVENT"
        found.append((name, text, events if stack[-1] == "VEVENT" else None))
        if name == "END":
            _ = stack.pop()
    return found


def _untouchable(document: str, may_change: set[str], dropped: set[int]) -> list[str]:
    kept: list[str] = []
    zone = False
    event = -1
    for name, raw, direct in _logical(document):
        zone = zone or raw.startswith("BEGIN:VTIMEZONE")
        if raw.startswith("BEGIN:VEVENT"):
            event += 1
        inside = event in dropped and not raw.startswith(("X-B", "END:VCALENDAR"))
        if not zone and not inside and not (direct is not None and name in may_change):
            kept.append(raw)
        zone = zone and not raw.startswith("END:VTIMEZONE")
    return kept


@pytest.mark.parametrize("seed", range(20))
def test_an_edit_changes_what_it_means_to_and_nothing_else(seed: int):
    rng = random.Random(seed)
    applied = 0
    for _ in range(40):
        document = _random_document(rng)
        before = _stored(document)
        after = _random_edit(rng, before)
        rescheduled = (after.starts_at, after.ends_at, after.timezone, after.rrule) != (
            before.starts_at,
            before.ends_at,
            before.timezone,
            before.rrule,
        )
        may_go = [each.original_start for each in before.overrides]
        changed = with_edits(document, UID, before, after, drop_dates=may_go)
        if changed is None:
            assert (after.title, after.description, after.location) == (
                before.title,
                before.description,
                before.location,
            ) and not rescheduled
            continue
        applied += 1

        # The document says what the edit asked for, and a second try has nothing to add.
        now = _stored(changed)
        assert replace(now, exdates=[], overrides=()) == replace(after, exdates=[], overrides=())
        assert with_edits(changed, UID, before, after, drop_dates=may_go) is None

        # Carried here by the store, the changed dates are the ones the document now has.
        carried = carry_overrides(before, after, drop=may_go)
        assert [_as_written(each) for each in carried] == [
            _as_written(each) for each in now.overrides
        ]

        old, new = _series(before), _series(after)
        expected = carry_cancellations(before.exdates, old, new) if old and new else []
        assert cancelled_instants(now.exdates) == cancelled_instants(expected)

        # Each override stands for the counterpart of its occurrence, or is gone with it.
        ids, ids_now = _override_ids(document), _override_ids(changed)
        pairs = counterparts(set(ids), old, new) if old and new else {}
        assert ids_now == [pairs[at].astimezone(UTC) for at in ids if at in pairs]
        dropped = {n + 1 for n, at in enumerate(ids) if at not in pairs}

        may_change = _TEXTS | _TIMES if rescheduled else _TEXTS
        assert _untouchable(document, may_change, dropped) == _untouchable(
            changed, may_change, set()
        )
    assert applied > 20


def _as_written(override: Override) -> Override:
    """A document's texts lose the space around them."""
    return replace(
        override,
        title=plain(override.title),
        description=plain(override.description),
        location=plain(override.location),
    )


def _series(event: EventView) -> Series | None:
    if event.rrule is None:
        return None
    return Series(event.starts_at, event.timezone, event.all_day, event.rrule)


def _override_ids(document: str) -> list[datetime]:
    _, overrides = Document(document).series(UID)
    form = "%Y%m%dT%H%M%S"
    found: list[datetime] = []
    for override in overrides:
        _, params, value = override.named("RECURRENCE-ID")[0].parts
        if "DATE" in params:
            found.append(datetime.strptime(value, "%Y%m%d").replace(tzinfo=UTC))
        elif value.endswith("Z"):
            found.append(datetime.strptime(value[:-1], form).replace(tzinfo=UTC))
        else:
            zone = ZoneInfo(params.removeprefix(";TZID="))
            found.append(datetime.strptime(value, form).replace(tzinfo=zone).astimezone(UTC))
    return found


@pytest.mark.parametrize(
    ("rule", "old", "new", "expected"),
    [
        ("FREQ=WEEKLY;BYDAY=MO", 1, 2, "FREQ=WEEKLY;BYDAY=TU"),
        ("FREQ=WEEKLY;COUNT=9;BYDAY=MO;WKST=SU", 1, 3, "FREQ=WEEKLY;COUNT=9;BYDAY=WE;WKST=SU"),
        ("FREQ=MONTHLY;BYMONTHDAY=1", 1, 5, "FREQ=MONTHLY;BYMONTHDAY=5"),
        # These name more than the day the series starts on.
        ("FREQ=WEEKLY;BYDAY=MO,WE", 1, 2, "FREQ=WEEKLY;BYDAY=MO,WE"),
        ("FREQ=WEEKLY;BYDAY=WE", 1, 2, "FREQ=WEEKLY;BYDAY=WE"),
        ("FREQ=MONTHLY;BYDAY=1MO", 1, 2, "FREQ=MONTHLY;BYDAY=1MO"),
        ("FREQ=DAILY", 1, 2, "FREQ=DAILY"),
    ],
)
def test_a_rule_that_names_the_starts_day_follows_it(rule: str, old: int, new: int, expected: str):
    assert following_start(rule, _madrid(old), _madrid(new)) == expected
