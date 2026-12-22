"""Cancelling an occurrence in a server's own document, and leaving the rest of it alone."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from services.calendar.ics import parse_ics
from services.calendar.ics_dates import without_occurrence
from services.calendar.ics_document import SeriesMismatch

UID = "s@remote"
NEW_YORK = ZoneInfo("America/New_York")

# What the store doesn't model, folded lines and a broken property included.
DOCUMENT = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Remote//EN
X-WR-CALNAME:Work
BEGIN:VTIMEZONE
TZID:America/New_York
BEGIN:STANDARD
DTSTART:20071104T020000
RRULE:FREQ=YEARLY;BYMONTH=11;BYDAY=1SU
TZOFFSETFROM:-0400
TZOFFSETTO:-0500
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:20070311T020000
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=2SU
TZOFFSETFROM:-0500
TZOFFSETTO:-0400
END:DAYLIGHT
END:VTIMEZONE
BEGIN:VEVENT
UID:s@remote
SUMMARY:Stand\u2028up with a title long enough that the server folds it over two
  lines
DTSTART;TZID="America/New_York";X-SOURCE="a:b;c":20260601T090000
DURATION:PT15M
RRULE:FREQ=DAILY
ORGANIZER;CN="Boss, The":mailto:boss@example.com
ATTENDEE;PARTSTAT=ACCEPTED;SCHEDULE-STATUS="2.0":mailto:ana@example.com
CREATED:not-a-date
X-APPLE-STRUCTURED-LOCATION;VALUE=URI:geo:1,2
BEGIN:VALARM
ACTION:DISPLAY
TRIGGER:-PT5M
RRULE:NONSENSE
DTSTART:19990101T000000Z
END:VALARM
END:VEVENT
BEGIN:VEVENT
UID:s@remote
RECURRENCE-ID;TZID=America/New_York:20260603T090000
DTSTART;TZID=America/New_York:20260603T110000
SUMMARY:Moved
END:VEVENT
BEGIN:VEVENT
UID:s@remote
RECURRENCE-ID:20260604T130000Z
DTSTART;TZID=America/New_York:20260604T120000
SUMMARY:Also moved
END:VEVENT
END:VCALENDAR
""".replace("\n", "\r\n")


def _nine(day: int, month: int = 6) -> datetime:
    return datetime(2026, month, day, 9, tzinfo=NEW_YORK).astimezone(UTC)


def _simple(dtstart: str, *lines: str) -> str:
    body = "".join(f"{line}\n" for line in (f"DTSTART{dtstart}", *lines))
    event = f"BEGIN:VEVENT\nUID:{UID}\n{body}END:VEVENT\n"
    return f"BEGIN:VCALENDAR\nVERSION:2.0\n{event}END:VCALENDAR\n"


def test_only_the_cancelled_date_is_added():
    changed = without_occurrence(DOCUMENT, UID, _nine(2))
    assert changed is not None
    added = 'EXDATE;TZID="America/New_York":20260602T090000\r\n'
    assert changed.count(added) == 1
    assert changed.replace(added, "") == DOCUMENT
    assert changed.index("RRULE:FREQ=DAILY") < changed.index(added) < changed.index("ORGANIZER")
    assert [event.exdates for event in parse_ics(changed)] == [[_nine(2).isoformat()]]


@pytest.mark.parametrize(
    ("day", "gone", "kept"), [(3, "SUMMARY:Moved", "Also moved"), (4, "Also moved", "Moved")]
)
def test_an_overridden_occurrence_loses_its_override_too(day: int, gone: str, kept: str):
    changed = without_occurrence(DOCUMENT, UID, _nine(day))
    assert changed is not None
    assert gone not in changed and kept in changed
    assert changed.count("BEGIN:VEVENT") == changed.count("END:VEVENT") == 2
    assert f"2026060{day}T090000" in changed


@pytest.mark.parametrize(
    ("dtstart", "start", "exdate"),
    [
        (";VALUE=DATE:20260601", datetime(2026, 6, 2, tzinfo=UTC), "EXDATE;VALUE=DATE:20260602"),
        (":20260601T090000Z", datetime(2026, 6, 2, 9, tzinfo=UTC), "EXDATE:20260602T090000Z"),
        (":20260601T090000", datetime(2026, 6, 2, 9, tzinfo=UTC), "EXDATE:20260602T090000"),
        (
            ";TZID=Eastern Standard Time:20260301T090000",
            _nine(20, month=3),
            "EXDATE;TZID=Eastern Standard Time:20260320T090000",
        ),
        # 02:30 doesn't exist on March 8, and the store holds that occurrence as 03:30.
        (
            ";TZID=America/New_York:20260301T023000",
            datetime(2026, 3, 8, 3, 30, tzinfo=NEW_YORK),
            "EXDATE;TZID=America/New_York:20260308T023000",
        ),
    ],
)
def test_the_date_is_written_in_the_form_of_the_series_start(
    dtstart: str, start: datetime, exdate: str
):
    changed = without_occurrence(_simple(dtstart, "RRULE:FREQ=DAILY"), UID, start)
    assert changed is not None and f"\n{exdate}\n" in changed
    [event] = parse_ics(changed)
    assert event.exdates == [start.astimezone(UTC).isoformat()]


def test_a_value_folded_into_a_million_pieces_is_read_in_step_with_its_size():
    """Anyone who can send an invitation can write one. Reading it again for every piece would
    run into the time limit on a test."""
    pieces = "DESCRIPTION:a\r\n" + " b\r\n" * 1_000_000
    document = _simple(":20260601T090000Z", "RRULE:FREQ=DAILY", pieces.rstrip())
    changed = without_occurrence(document, UID, datetime(2026, 6, 3, 9, tzinfo=UTC))
    assert changed is not None
    assert pieces.rstrip() in changed


def test_an_occurrence_already_cancelled_changes_nothing():
    document = _simple(
        ":20260601T090000Z", "RRULE:FREQ=DAILY", "EXDATE:20260602T090000Z,20260603T090000Z"
    )
    assert without_occurrence(document, UID, datetime(2026, 6, 3, 9, tzinfo=UTC)) is None


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        ("nonsense", "can't be read"),
        (_simple(":20260601T090000Z", "RRULE:FREQ=DAILY").replace(UID, "other"), "no such event"),
        (_simple(":20260601T090000Z"), "doesn't repeat"),
        (_simple(":20260601T100000Z", "RRULE:FREQ=DAILY"), "no occurrence at that time"),
        (_simple(":20260601T090000Z", "RRULE:FREQ=NEVER"), "can't be read"),
        (
            DOCUMENT.replace("RECURRENCE-ID:", "RECURRENCE-ID;RANGE=THISANDFUTURE:"),
            "changes partway",
        ),
    ],
)
def test_a_document_without_that_occurrence_is_refused(document: str, reason: str):
    start = _nine(2) if "New_York" in document else datetime(2026, 6, 2, 9, tzinfo=UTC)
    with pytest.raises(SeriesMismatch, match=reason):
        _ = without_occurrence(document, UID, start)
