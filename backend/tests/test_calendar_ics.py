"""ICS import/export (`CAL-2`) — round-trip fidelity and merge behaviour."""

from __future__ import annotations

import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlmodel import Session

from core.db import init_db, make_engine
from core.vault import Vault
from models.calendar import CalendarEvent
from services.calendar import CalendarService
from services.calendar.ics import export_ics, parse_ics, read_ics
from services.calendar.ics_files import export_calendar, import_into
from services.calendar.recurrence import expand

OWNER = "operator"
MADRID = ZoneInfo("Europe/Madrid")


async def _service() -> CalendarService:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    return CalendarService(engine, vault)


async def test_round_trip_is_lossless_for_every_field_we_model():
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Work")
    original = await service.create_event(
        OWNER,
        calendar.id,
        title="Sprint planning",
        starts_at=datetime(2026, 6, 8, 14, 0, tzinfo=MADRID).astimezone(UTC),
        ends_at=datetime(2026, 6, 8, 15, 30, tzinfo=MADRID).astimezone(UTC),
        timezone="Europe/Madrid",
        description="Review the backlog.",
        location="Zoom",
        rrule="FREQ=WEEKLY;BYDAY=MO;COUNT=6",
    )
    _ = await service.cancel_occurrence(
        OWNER, original.id, datetime(2026, 6, 15, 14, 0, tzinfo=MADRID).astimezone(UTC)
    )
    original = await service.get_event(OWNER, original.id)

    document = await export_calendar(service, OWNER, calendar.id)

    other = await _service()
    target = await other.create_calendar(OWNER, "Imported")
    result = await import_into(other, OWNER, target.id, document)
    assert (result.created, result.updated, result.skipped) == (1, 0, 0)

    imported = (await other.list_events(OWNER, target.id))[0]
    assert imported.uid == original.uid
    assert imported.title == original.title
    assert imported.description == original.description
    assert imported.location == original.location
    assert imported.starts_at == original.starts_at
    assert imported.ends_at == original.ends_at
    assert imported.timezone == "Europe/Madrid"
    assert imported.all_day is False
    assert imported.rrule == original.rrule
    assert imported.exdates == original.exdates


async def test_all_day_round_trips_as_dates_and_keeps_its_day():
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Personal")
    _ = await service.create_event(
        OWNER,
        calendar.id,
        title="On-call",
        starts_at=datetime(2026, 6, 9, tzinfo=UTC),
        ends_at=datetime(2026, 6, 11, tzinfo=UTC),
        all_day=True,
    )

    document = await export_calendar(service, OWNER, calendar.id)
    text = document.decode()
    assert "DTSTART;VALUE=DATE:20260609" in text
    assert "DTEND;VALUE=DATE:20260611" in text

    other = await _service()
    target = await other.create_calendar(OWNER, "Imported")
    _ = await import_into(other, OWNER, target.id, document)
    imported = (await other.list_events(OWNER, target.id))[0]
    assert imported.all_day is True
    assert imported.starts_at == datetime(2026, 6, 9, tzinfo=UTC)
    assert imported.ends_at == datetime(2026, 6, 11, tzinfo=UTC)


async def test_timed_events_are_written_with_their_tzid_not_flattened_to_utc():
    """The instant alone would round-trip; the zone would not — and the zone is what a
    recurrence has to be expanded in."""
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Work")
    event = await service.create_event(
        OWNER,
        calendar.id,
        title="Standup",
        starts_at=datetime(2026, 6, 8, 9, 0, tzinfo=MADRID).astimezone(UTC),
        timezone="Europe/Madrid",
    )
    text = export_ics([event]).decode()
    assert "DTSTART;TZID=Europe/Madrid:20260608T090000" in text


async def test_reimporting_the_same_file_updates_instead_of_duplicating():
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Work")
    _ = await service.create_event(
        OWNER,
        calendar.id,
        title="Standup",
        starts_at=datetime(2026, 6, 8, 9, tzinfo=UTC),
    )
    document = await export_calendar(service, OWNER, calendar.id)

    first = await import_into(service, OWNER, calendar.id, document)
    second = await import_into(service, OWNER, calendar.id, document)
    assert first.updated == 1 and second.updated == 1
    assert len(await service.list_events(OWNER, calendar.id)) == 1


async def test_an_import_updates_a_matching_uid_in_place():
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Work")
    event = await service.create_event(
        OWNER, calendar.id, title="Old title", starts_at=datetime(2026, 6, 8, 9, tzinfo=UTC)
    )

    document = f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
BEGIN:VEVENT
UID:{event.uid}
SUMMARY:New title
DTSTART:20260608T110000Z
DTEND:20260608T120000Z
END:VEVENT
END:VCALENDAR
"""
    result = await import_into(service, OWNER, calendar.id, document)
    assert (result.created, result.updated) == (0, 1)

    stored = await service.get_event(OWNER, event.id)
    assert stored.title == "New title"
    assert stored.starts_at == datetime(2026, 6, 8, 11, tzinfo=UTC)


async def test_duration_stands_in_for_a_missing_dtend():
    parsed = parse_ics(
        """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
BEGIN:VEVENT
UID:duration@test
SUMMARY:Ninety minutes
DTSTART:20260608T090000Z
DURATION:PT1H30M
END:VEVENT
END:VCALENDAR
"""
    )
    assert len(parsed) == 1
    assert parsed[0].ends_at - parsed[0].starts_at == timedelta(minutes=90)


async def test_a_floating_datetime_is_read_as_utc():
    parsed = parse_ics(
        """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
BEGIN:VEVENT
UID:floating@test
SUMMARY:No zone at all
DTSTART:20260608T090000
DTEND:20260608T100000
END:VEVENT
END:VCALENDAR
"""
    )
    assert parsed[0].starts_at == datetime(2026, 6, 8, 9, tzinfo=UTC)
    assert parsed[0].timezone == "UTC"


async def test_an_unknown_tzid_falls_back_to_utc_rather_than_losing_the_event():
    parsed = parse_ics(
        """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
BEGIN:VEVENT
UID:weird@test
SUMMARY:Proprietary zone
DTSTART;TZID=Customized Time Zone:20260608T090000
DTEND;TZID=Customized Time Zone:20260608T100000
END:VEVENT
END:VCALENDAR
"""
    )
    assert len(parsed) == 1
    assert parsed[0].timezone == "UTC"


def _defining(tzid: str, winter: int, summer: int) -> str:
    """An event at 09:00 on June 8 in a zone the document defines, by its hours from UTC, with
    the EU's dates for summer time."""
    return f"""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VTIMEZONE
TZID:{tzid}
BEGIN:STANDARD
DTSTART:16010101T030000
TZOFFSETFROM:{summer:+03d}00
TZOFFSETTO:{winter:+03d}00
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:16010101T020000
TZOFFSETFROM:{winter:+03d}00
TZOFFSETTO:{summer:+03d}00
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3
END:DAYLIGHT
END:VTIMEZONE
BEGIN:VEVENT
UID:zoned@test
DTSTART;TZID="{tzid}":20260608T090000
RRULE:FREQ=WEEKLY
END:VEVENT
END:VCALENDAR
"""


@pytest.mark.parametrize(
    ("tzid", "winter", "summer", "name"),
    [
        ("Romance Standard Time", 1, 2, "Europe/Paris"),
        ("/vendor.example/20260101_1/Europe/Berlin", 1, 2, "Europe/Berlin"),
        # A definition that disagrees with the name's zone wins, and has no name of its own.
        ("Romance Standard Time", 1, 1, "UTC"),
        ("Romance Standard Time", 3, 3, "UTC"),
        ("tzone://Microsoft/Custom", 1, 2, "UTC"),
    ],
)
def test_a_defined_zone_is_the_one_its_name_stands_for(
    tzid: str, winter: int, summer: int, name: str
):
    [event] = parse_ics(_defining(tzid, winter, summer))
    assert event.starts_at == datetime(2026, 6, 8, 9 - summer, tzinfo=UTC)
    assert event.timezone == name


def test_each_document_is_read_by_its_own_definition_of_a_zone():
    for offset in (3, -5, 3):
        [event] = parse_ics(_defining("tzone://Microsoft/Custom", offset, offset))
        assert event.starts_at == datetime(2026, 6, 8, 9 - offset, tzinfo=UTC)

    [undefined] = parse_ics(
        "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:u\n"
        + 'DTSTART;TZID="tzone://Microsoft/Custom":20260608T090000\n'
        + "END:VEVENT\nEND:VCALENDAR\n"
    )
    assert undefined.starts_at == datetime(2026, 6, 8, 9, tzinfo=UTC)


async def test_a_malformed_event_is_skipped_not_fatal():
    """One bad entry in a file the operator didn't write must not cost them the rest."""
    parsed = parse_ics(
        """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
BEGIN:VEVENT
UID:no-start@test
SUMMARY:Missing DTSTART
END:VEVENT
BEGIN:VEVENT
UID:fine@test
SUMMARY:Perfectly fine
DTSTART:20260608T090000Z
DTEND:20260608T100000Z
END:VEVENT
END:VCALENDAR
"""
    )
    assert [event.uid for event in parsed] == ["fine@test"]


async def test_a_cancelled_date_of_the_wrong_type_does_not_cost_the_event():
    document = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
BEGIN:VEVENT
UID:mixed@test
DTSTART:20260608T090000Z
RRULE:FREQ=DAILY
EXDATE;VALUE=PERIOD:20260609T090000Z/PT1H
EXDATE:20260610T090000Z
END:VEVENT
BEGIN:VEVENT
UID:broken@test
DTSTART:soon
END:VEVENT
BEGIN:VEVENT
SUMMARY:Nameless
END:VEVENT
END:VCALENDAR
"""
    read = read_ics(document)
    assert [(e.uid, e.exdates) for e in read.events] == [
        ("mixed@test", ["2026-06-10T09:00:00+00:00"])
    ]
    assert read.unread == ["mixed@test", "broken@test", None]


async def test_an_event_the_store_rejects_is_counted_as_skipped():
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Work")
    result = await import_into(
        service,
        OWNER,
        calendar.id,
        """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
BEGIN:VEVENT
UID:bad-rule@test
SUMMARY:Impossible rule
DTSTART:20260608T090000Z
DTEND:20260608T100000Z
RRULE:FREQ=NEVER
END:VEVENT
BEGIN:VEVENT
UID:good@test
SUMMARY:Fine
DTSTART:20260608T090000Z
DTEND:20260608T100000Z
END:VEVENT
END:VCALENDAR
""",
    )
    assert (result.created, result.skipped) == (1, 1)
    assert [event.uid for event in await service.list_events(OWNER, calendar.id)] == ["good@test"]


AT_NINE = "DTSTART:20260608T090000Z"
NINES = "9" * 5000


@pytest.mark.parametrize(
    "event",
    [
        "DTSTART;TZID=Asia/Tokyo:00010101T000000",
        "DTSTART;TZID=America/New_York:99991231T230000",
        "DTSTART;VALUE=DATE:99991231",
        f"{AT_NINE}\nDTEND:soon",
        f"{AT_NINE}\nDURATION:P1Y",
        f"{AT_NINE}\nDURATION:-P{NINES}D",
        f"{AT_NINE}\nRRULE:FREQ=DAILY;INTERVAL=0",
        f"{AT_NINE}\nRRULE:FREQ=DAILY;INTERVAL={NINES}",
        f"{AT_NINE}\nRRULE:FREQ=DAILY;COUNT={NINES}",
        f"{AT_NINE}\nRRULE:FREQ=SECONDLY",
        f"{AT_NINE}\nRRULE:FREQ=HOURLY;BYMONTH=2;BYMONTHDAY=30",
        "DTSTART:10010101T090000Z\nRRULE:FREQ=HOURLY",
    ],
)
async def test_an_event_the_calendar_cannot_hold_costs_only_itself(event: str):
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Work")
    held = "".join(
        f"BEGIN:VEVENT\nUID:{uid}\n{lines}\nEND:VEVENT\n"
        for uid, lines in (("bad@test", event), ("good@test", AT_NINE))
    )
    document = f"BEGIN:VCALENDAR\n{held}END:VCALENDAR\n"
    result = await import_into(service, OWNER, calendar.id, document)
    assert (result.created, result.skipped) == (1, 1)
    assert [e.uid for e in await service.list_events(OWNER, calendar.id)] == ["good@test"]


@pytest.mark.parametrize("starts", [AT_NINE, "DTSTART;VALUE=DATE:20260608"])
@pytest.mark.parametrize(
    "lasts",
    ["DTEND;VALUE=DATE:99991231", "DTEND:99991231", "DURATION:P999999999D", f"DURATION:P{NINES}D"],
)
async def test_an_event_that_ends_after_the_calendar_does_goes_on(starts: str, lasts: str):
    if starts == AT_NINE and lasts.startswith("DTEND"):
        lasts = "DTEND:99991231T235959Z"
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Work")
    document = "BEGIN:VCALENDAR\n" + "".join(
        f"BEGIN:VEVENT\nUID:{uid}\n{starts}\n{lasts}\n{rule}END:VEVENT\n"
        for uid, rule in (("one", ""), ("series", "RRULE:FREQ=DAILY\n"))
    )
    result = await import_into(service, OWNER, calendar.id, f"{document}END:VCALENDAR\n")
    assert (result.created, result.skipped) == (2, 0)
    much_later = datetime(2031, 3, 4, tzinfo=UTC)
    found = await service.occurrences(OWNER, much_later, much_later + timedelta(hours=23))
    # Were each date of the series endless too, all those before would show on this day.
    assert len([o for o in found if not o.recurring]) == 1
    assert len([o for o in found if o.recurring]) <= 2


@pytest.mark.parametrize("tzid", ["x/" * 400 + "y", "x" * 5000, "/" + "a/" * 3000])
async def test_a_zone_name_that_is_no_name_costs_no_event(tzid: str):
    document = f"BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:u\nDTSTART;TZID={tzid}:20260608T090000\n"
    [event] = parse_ics(f"{document}END:VEVENT\nEND:VCALENDAR\n")
    assert (event.starts_at, event.timezone) == (datetime(2026, 6, 8, 9, tzinfo=UTC), "UTC")


async def test_a_zone_definition_that_never_advances_is_not_walked():
    document = _defining("tzone://Microsoft/Custom", 1, 2)
    read = read_ics(document.replace("RRULE:FREQ=YEARLY;", "RRULE:FREQ=YEARLY;INTERVAL=0;"))
    assert (read.events, read.unread) == ([], ["zoned@test"])


def test_an_extreme_changed_or_cancelled_date_costs_only_itself():
    series = f"BEGIN:VEVENT\nUID:s\n{AT_NINE}\nRRULE:FREQ=DAILY\nEXDATE:20260610T090000Z\n"
    series += "EXDATE;TZID=Asia/Tokyo:00010101T000000\nEND:VEVENT\n"
    good = f"RECURRENCE-ID:20260609T090000Z\n{AT_NINE}"
    for bad in (
        f"RECURRENCE-ID;TZID=Asia/Tokyo:00010101T000000\n{AT_NINE}",
        "RECURRENCE-ID:20260611T090000Z\nDTSTART;TZID=Asia/Tokyo:00010101T000000",
        f"RECURRENCE-ID:20260611T090000Z\n{AT_NINE}\nDURATION:soon",
        f"RECURRENCE-ID:20260611T090000Z\n{AT_NINE}\nSEQUENCE:{NINES}",
    ):
        dates = "".join(f"BEGIN:VEVENT\nUID:s\n{date}\nEND:VEVENT\n" for date in (bad, good))
        read = read_ics(f"BEGIN:VCALENDAR\n{series}{dates}END:VCALENDAR\n")
        [event] = read.events
        assert [o.original_start.day for o in event.overrides] == [9]
        assert event.exdates == ["2026-06-10T09:00:00+00:00"] and read.unread == ["s", "s"]


def test_a_series_until_the_last_day_there_is_goes_on():
    document = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:u\n"
    document += "DTSTART;TZID=America/New_York:20260608T090000\n"
    document += "RRULE:FREQ=DAILY;UNTIL=99991231\nEND:VEVENT\nEND:VCALENDAR\n"
    [event] = parse_ics(document)
    start = datetime(2027, 6, 8, tzinfo=UTC)
    found = expand(
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        timezone=event.timezone,
        all_day=event.all_day,
        rrule=event.rrule,
        window_start=start,
        window_end=start + timedelta(days=2),
    )
    assert len(found) == 2


async def test_a_stored_event_that_cannot_be_worked_out_leaves_the_rest():
    """As one stored before such an event was refused."""
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Work")
    at = datetime(2026, 6, 8, 9, tzinfo=UTC)
    for title in ("Bad", "Good"):
        _ = await service.create_event(
            OWNER, calendar.id, title=title, starts_at=at, timezone="Asia/Tokyo", rrule="FREQ=DAILY"
        )
    [bad, _] = await service.list_events(OWNER)
    with Session(service.engine) as session:
        row = session.get_one(CalendarEvent, bad.id)
        row.timezone, row.rrule = "Nowhere/Land", "FREQ=DAILY;INTERVAL=0"
        session.add(row)
        session.commit()

    shown = await service.occurrences(OWNER, at, at + timedelta(hours=1))
    assert [o.title for o in shown] == ["Good"]
    assert [o.title for o in await service.upcoming(OWNER, after=at)] == ["Good"]
    exported = parse_ics(await export_calendar(service, OWNER, calendar.id))
    assert [event.title for event in exported] == ["Good"]


async def test_a_repeating_event_in_a_zone_only_its_document_knows_is_said_to_be_off():
    read = read_ics(_defining("tzone://Microsoft/Custom", 1, 2))
    assert len(read.events) == 1 and read.unread == ["zoned@test"]
    assert read_ics(_defining("Romance Standard Time", 1, 2)).unread == []


async def test_an_unreadable_document_is_rejected():
    with pytest.raises(ValueError):
        _ = parse_ics("this is not a calendar at all")


async def test_export_names_the_calendar():
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Ops / On-call")
    document = (await export_calendar(service, OWNER, calendar.id)).decode()
    assert "X-WR-CALNAME:Ops / On-call" in document
    assert "PRODID:-//Hephaestus//Calendar//EN" in document
