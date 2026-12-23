"""Dates of a series changed on their own (`CAL-1`): stored, shown, carried and exchanged.

What they do on a calendar's server is in `test_caldav_changes.py`.
"""

from __future__ import annotations

import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlmodel import Session, select

from core.db import init_db, make_engine
from core.vault import Vault
from models.calendar import CalendarOverride
from services.calendar import CalendarService, EventView, OccurrenceView
from services.calendar.caldav import CalDavSync
from services.calendar.ics import read_ics
from services.calendar.ics_dates import with_date
from services.calendar.ics_files import ImportResult, export_calendar, import_into
from services.calendar.occurrences import original_start_of
from services.calendar.views import DateEdit, Override

OWNER = "operator"
HOUR, DAY = timedelta(hours=1), timedelta(days=1)
MONDAY = datetime(2026, 6, 1, 9, tzinfo=UTC)


async def _series(rrule: str = "FREQ=WEEKLY", *, all_day: bool = False) -> _Kept:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    service = CalendarService(engine, vault)
    calendar = await service.create_calendar(OWNER, "Home")
    event = await service.create_event(
        OWNER,
        calendar.id,
        title="Yoga",
        starts_at=MONDAY,
        ends_at=MONDAY + HOUR,
        timezone="UTC",
        all_day=all_day,
        location="Studio",
        rrule=rrule,
    )
    return _Kept(service, event)


class _Kept:
    """A series on a calendar without a server."""

    def __init__(self, service: CalendarService, event: EventView) -> None:
        self.service: CalendarService = service
        self.changes: CalDavSync = CalDavSync(service)
        self.id: str = event.id
        self.calendar_id: str = event.calendar_id

    async def event(self) -> EventView:
        return await self.service.get_event(OWNER, self.id)

    async def change(self, original: datetime, edit: DateEdit) -> OccurrenceView:
        return await self.changes.change_occurrence(OWNER, self.id, original, **edit)

    async def shown(self, start: datetime, end: datetime) -> list[datetime]:
        return [o.starts_at for o in await self.service.occurrences(OWNER, start, end)]

    async def read(self, document: str) -> ImportResult:
        return await import_into(self.service, OWNER, self.calendar_id, document)


# --- shown -------------------------------------------------------------------


async def test_a_date_shows_only_where_it_was_moved_to():
    kept = await _series()
    week = 7 * DAY
    second = MONDAY + week
    # Past its neighbour, and to before the series begins.
    _ = await kept.change(second, {"starts_at": second + 9 * DAY})
    _ = await kept.change(second + week, {"starts_at": MONDAY - 3 * DAY})

    assert await kept.shown(second - HOUR, second + HOUR) == []
    assert await kept.shown(second + 9 * DAY, second + 10 * DAY) == [second + 9 * DAY]
    assert await kept.shown(MONDAY - 4 * DAY, MONDAY - 2 * DAY) == [MONDAY - 3 * DAY]
    assert await kept.shown(MONDAY - 4 * DAY, second + 15 * DAY) == [
        MONDAY - 3 * DAY,
        MONDAY,
        second + 9 * DAY,
        second + 2 * week,
    ]


async def test_what_comes_next_counts_moved_dates():
    kept = await _series()
    after = MONDAY + HOUR
    _ = await kept.change(MONDAY + 28 * DAY, {"starts_at": MONDAY + DAY, "title": "Early"})
    [found] = await kept.service.upcoming(OWNER, after=after)
    assert (found.title, found.starts_at, found.changed) == ("Early", MONDAY + DAY, True)
    _ = await kept.changes.cancel_occurrence(OWNER, kept.id, MONDAY + 28 * DAY)
    _ = await kept.change(MONDAY + 7 * DAY, {"starts_at": MONDAY + 30 * DAY})
    [found] = await kept.service.upcoming(OWNER, after=after)
    assert (found.starts_at, found.changed) == (MONDAY + 14 * DAY, False)


async def test_a_date_is_known_by_its_original_start_wherever_it_shows():
    kept = await _series("FREQ=DAILY")
    second, third = MONDAY + DAY, MONDAY + 2 * DAY
    moved = await kept.change(second, {"starts_at": second + HOUR})
    assert moved.occurrence_id == f"{kept.id}@{second.isoformat()}"
    event = await kept.event()
    assert original_start_of(event, second + HOUR) == second
    assert original_start_of(event, second) == second

    _ = await kept.change(second, {"starts_at": third})
    with pytest.raises(ValueError, match="two dates"):
        _ = original_start_of(await kept.event(), third)
    # The two change places.
    _ = await kept.change(third, {"starts_at": second})
    event = await kept.event()
    assert original_start_of(event, third) == second
    assert original_start_of(event, second) == third


async def test_all_day_dates_move_by_whole_days():
    kept = await _series("FREQ=WEEKLY", all_day=True)
    monday = MONDAY.replace(hour=0)
    moved = await kept.change(monday + 7 * DAY, {"starts_at": monday + 8 * DAY + 5 * HOUR})
    assert (moved.starts_at, moved.ends_at) == (monday + 8 * DAY, monday + 9 * DAY)
    assert await kept.shown(monday + 2 * DAY, monday + 14 * DAY) == [monday + 8 * DAY]


async def test_a_new_start_keeps_the_length_the_date_has():
    kept = await _series()
    changed = await kept.change(MONDAY, {"ends_at": MONDAY + 3 * HOUR, "location": ""})
    assert (changed.ends_at, changed.location) == (MONDAY + 3 * HOUR, None)
    changed = await kept.change(MONDAY, {"starts_at": MONDAY + DAY})
    assert changed.ends_at == MONDAY + DAY + 3 * HOUR
    with pytest.raises(ValueError, match="title must not be empty"):
        _ = await kept.change(MONDAY, {"title": " "})


# --- stored ------------------------------------------------------------------


async def test_a_changed_date_is_sealed_and_goes_with_its_event():
    kept = await _series()
    _ = await kept.change(MONDAY, {"title": "Divorce lawyer", "description": "Bring papers"})
    with Session(kept.service.engine) as session:
        [row] = session.exec(select(CalendarOverride)).all()
    sealed = f"{row.title_enc} {row.description_enc} {row.location_enc}"
    assert not any(word in sealed for word in ("Divorce", "papers", "Studio"))

    await kept.changes.delete_event(OWNER, kept.id)
    with Session(kept.service.engine) as session:
        assert session.exec(select(CalendarOverride)).all() == []


async def test_an_edit_of_the_series_reaches_only_what_a_date_shares_with_it():
    kept = await _series()
    second, third = MONDAY + 7 * DAY, MONDAY + 14 * DAY
    _ = await kept.change(second, {"title": "Pilates"})
    _ = await kept.change(third, {"starts_at": third + 5 * HOUR})
    edited = await kept.changes.update_event(
        OWNER,
        kept.id,
        title="Stretching",
        location="Park",
        starts_at=MONDAY + DAY,
        ends_at=MONDAY + DAY + 2 * HOUR,
    )
    assert [
        (o.original_start, o.title, o.location, o.starts_at, o.ends_at) for o in edited.overrides
    ] == [
        (second + DAY, "Pilates", "Park", second + DAY, second + DAY + 2 * HOUR),
        (third + DAY, "Stretching", "Park", third + 5 * HOUR, third + 6 * HOUR),
    ]
    with pytest.raises(ValueError, match="has a time of its own"):
        _ = await kept.changes.update_event(OWNER, kept.id, all_day=True)
    assert await kept.event() == edited


# --- exchanged ---------------------------------------------------------------


async def test_changed_dates_survive_a_round_trip():
    kept = await _series()
    second = MONDAY + 7 * DAY
    _ = await kept.change(second, {"starts_at": second + DAY, "timezone": "Europe/Madrid"})
    _ = await kept.change(MONDAY, {"all_day": True, "description": "Off; site"})
    before = await kept.event()
    document = (await export_calendar(kept.service, OWNER, kept.calendar_id)).decode()
    assert document.count("RECURRENCE-ID:") == 2 and document.count("RRULE") == 1

    other = await kept.service.create_calendar(OWNER, "Copy")
    _ = await import_into(kept.service, OWNER, other.id, document)
    [copy] = await kept.service.list_events(OWNER, other.id)
    assert copy.overrides == before.overrides and len(copy.overrides) == 2
    again = await kept.read(document)
    assert (again.updated, again.skipped) == (1, 0)
    assert (await kept.event()).overrides == before.overrides


def _file(uid: str, *events: str) -> str:
    held = "".join(f"BEGIN:VEVENT\nUID:{uid}\n{event}\nEND:VEVENT\n" for event in events)
    return f"BEGIN:VCALENDAR\nVERSION:2.0\n{held}END:VCALENDAR\n"


SECOND = "RECURRENCE-ID:20260608T090000Z"


async def test_a_file_with_only_some_dates_of_a_series_here_changes_those():
    """As the update an organizer sends for one date."""
    kept = await _series()
    uid, third = (await kept.event()).uid, MONDAY + 14 * DAY
    _ = await kept.change(third, {"title": "Mine"})
    moved = _file(uid, f"{SECOND}\nSUMMARY:Moved\nDTSTART:20260609T100000Z")
    result = await kept.read(moved)
    assert (result.created, result.updated) == (0, 1)
    event = await kept.event()
    assert (event.title, event.rrule) == ("Yoga", "FREQ=WEEKLY")
    assert [o.title for o in event.overrides] == ["Moved", "Mine"]

    _ = await kept.read(moved.replace("SUMMARY:Moved", "SUMMARY:Moved\nSTATUS:CANCELLED"))
    assert await kept.shown(MONDAY + DAY, third + DAY) == [third]
    # The organizer brings the date back.
    _ = await kept.read(moved)
    assert await kept.shown(MONDAY + DAY, third + DAY) == [MONDAY + 8 * DAY + HOUR, third]


async def test_dates_of_a_series_that_is_nowhere_make_one_event():
    kept = await _series()
    dates = [
        f"{SECOND}\nSUMMARY:Call\nDTSTART:20260608T120000Z\nDURATION:PT1H",
        "RECURRENCE-ID:20260615T090000Z\nSUMMARY:Call\nDTSTART:20260615T090000Z\nDURATION:PT1H",
    ]
    document = _file("invited@x", *dates)
    for _ in range(2):
        result = await kept.read(document)
        assert (result.created + result.updated, result.skipped) == (1, 0)
    found = await kept.service.find_by_uid(OWNER, kept.calendar_id, "invited@x")
    assert found is not None and found.rrule is None
    window = (MONDAY + DAY, MONDAY + 20 * DAY)
    calls = [o for o in await kept.service.occurrences(OWNER, *window) if o.title == "Call"]
    assert [o.starts_at.hour for o in calls] == [12, 9]

    _ = await kept.changes.cancel_occurrence(OWNER, found.id, MONDAY + 7 * DAY)
    calls = [o for o in await kept.service.occurrences(OWNER, *window) if o.title == "Call"]
    assert [o.starts_at.hour for o in calls] == [9]
    exported = (await export_calendar(kept.service, OWNER, kept.calendar_id)).decode()
    [entry] = [e for e in read_ics(exported).events if e.uid == "invited@x"]
    assert entry.loose_dates and entry.starts_at.hour == 9
    with pytest.raises(ValueError, match="last date"):
        _ = await kept.changes.cancel_occurrence(OWNER, found.id, MONDAY + 14 * DAY)


CALLS = [
    f"{SECOND}\nSUMMARY:Call\nDTSTART:20260608T120000Z\nDURATION:PT1H",
    "RECURRENCE-ID:20260615T090000Z\nSUMMARY:Call\nDTSTART:20260615T110000Z\nDURATION:PT1H",
]


async def test_dates_of_one_series_from_two_files_join():
    kept = await _series()
    for number, date in enumerate([*CALLS, CALLS[0].replace("T12", "T13")]):
        result = await kept.read(_file("invited@x", date))
        assert (result.created, result.updated, result.skipped) == (not number, bool(number), 0)
    window = (MONDAY + DAY, MONDAY + 20 * DAY)
    calls = [o for o in await kept.service.occurrences(OWNER, *window) if o.title == "Call"]
    assert [(o.starts_at.day, o.starts_at.hour) for o in calls] == [(8, 13), (15, 11)]
    assert all(o.recurring for o in calls)


async def test_a_date_stored_as_a_plain_event_is_joined_by_the_next():
    """As one from before a single date was kept as a changed one."""
    kept = await _series()
    _ = await kept.read(_file("invited@x", CALLS[0].split("\n", 1)[1]))
    _ = await kept.read(_file("invited@x", CALLS[1]))
    found = await kept.service.find_by_uid(OWNER, kept.calendar_id, "invited@x")
    assert found is not None
    calls = await kept.service.occurrences(OWNER, MONDAY + DAY, MONDAY + 20 * DAY)
    assert [o.starts_at.day for o in calls if o.event_id == found.id] == [8, 15]
    # The same date again is that event, not another.
    other = await _series()
    _ = await other.read(_file("invited@x", CALLS[0].split("\n", 1)[1]))
    _ = await other.read(_file("invited@x", CALLS[0]))
    calls = await other.service.occurrences(OWNER, MONDAY + DAY, MONDAY + 20 * DAY)
    assert [o.starts_at.hour for o in calls if o.title == "Call"] == [12]


async def test_a_single_date_of_a_series_is_edited_like_any_event():
    kept = await _series()
    _ = await kept.read(_file("invited@x", CALLS[0]))
    found = await kept.service.find_by_uid(OWNER, kept.calendar_id, "invited@x")
    assert found is not None
    noon = MONDAY + 7 * DAY + 3 * HOUR
    window = (MONDAY + DAY, MONDAY + 13 * DAY)
    [_, call] = await kept.service.occurrences(OWNER, *window)
    assert (call.starts_at, call.recurring) == (noon, False)

    _ = await kept.changes.update_event(OWNER, found.id, title="Talk", starts_at=noon + HOUR)
    [_, call] = await kept.service.occurrences(OWNER, *window)
    assert (call.title, call.starts_at, call.ends_at) == ("Talk", noon + HOUR, noon + 2 * HOUR)

    # Made to repeat, it is a series of its own, from where the date is.
    repeated = await kept.changes.update_event(OWNER, found.id, rrule="FREQ=DAILY")
    assert (repeated.starts_at, repeated.title, repeated.overrides) == (noon + HOUR, "Talk", ())
    assert await kept.shown(noon, noon + 2 * DAY) == [noon + HOUR, noon + HOUR + DAY]


async def test_a_single_date_that_is_cancelled_does_not_show():
    kept = await _series()
    _ = await kept.read(_file("invited@x", f"{CALLS[0]}\nSTATUS:CANCELLED"))
    assert await kept.shown(MONDAY + DAY, MONDAY + 13 * DAY) == [MONDAY + 7 * DAY]


SERIES = "SUMMARY:Yoga\nDTSTART;TZID=Europe/Madrid:20260601T090000\nRRULE:FREQ=DAILY"
JUNE_8 = datetime(2026, 6, 8, tzinfo=UTC)


@pytest.mark.parametrize(
    ("series", "named", "original"),
    [
        # Without a zone, on the series' own clock.
        (SERIES, ":20260608T090000", JUNE_8 + 7 * HOUR),
        # Midnight of the day it is on.
        (SERIES, ";TZID=Europe/Madrid:20260608T000000", JUNE_8 + 7 * HOUR),
        # Midnight in Madrid, written in UTC.
        ("DTSTART;VALUE=DATE:20260601\nRRULE:FREQ=WEEKLY", ":20260607T220000Z", JUNE_8),
        ("DTSTART;VALUE=DATE:20260601\nRRULE:FREQ=WEEKLY", ":20260608T090000Z", JUNE_8),
        # A date and the next both are the series', and so are both clocks' readings.
        ("DTSTART;VALUE=DATE:20260601\nRRULE:FREQ=DAILY", ":20260607T220000Z", None),
        ("DTSTART;TZID=Europe/Madrid:20260601T090000\nRRULE:FREQ=HOURLY", ":20260608T090000", None),
        (SERIES, ":20260608T100000", None),
        # A day, on which the series has one date or several.
        (SERIES, ";VALUE=DATE:20260608", JUNE_8 + 7 * HOUR),
        ("DTSTART:20260601T090000Z\nRRULE:FREQ=DAILY;BYHOUR=9,15", ";VALUE=DATE:20260608", None),
        # An extra date, exactly.
        (f"{SERIES}\nRDATE;TZID=Europe/Madrid:20260608T000000",
         ";TZID=Europe/Madrid:20260608T000000", JUNE_8 - 2 * HOUR),
    ],
)  # fmt: skip
def test_a_date_named_in_another_form_is_read_only_where_one_fits(
    series: str, named: str, original: datetime | None
):
    date = f"RECURRENCE-ID{named}\nSUMMARY:Moved\nDTSTART:20260608T150000Z\nDURATION:PT1H"
    read = read_ics(_file("s@x", series, date))
    [event] = read.events
    assert [o.original_start for o in event.overrides] == ([original] if original else [])
    assert read.unread == ([] if original else ["s@x"])
    # A cancelled date is told by the same reading.
    read = read_ics(_file("s@x", f"{series}\nEXDATE{named}"))
    assert read.events[0].exdates == ([original.isoformat()] if original else [])
    assert read.unread == ([] if original else ["s@x"])


def test_naming_dates_in_another_form_walks_the_series_once():
    dates = [
        f"RECURRENCE-ID:{MONDAY + n * DAY:%Y%m%dT%H%M%S}\nDTSTART:20260608T150000Z"
        for n in range(3000)
    ]
    began = time.perf_counter()
    [event] = read_ics(_file("s@x", SERIES, *dates)).events
    assert len(event.overrides) == 3000
    assert time.perf_counter() - began < 10


@pytest.mark.parametrize(
    ("date", "original", "title", "unread"),
    [
        # Other apps name a timed occurrence by its date alone.
        ("RECURRENCE-ID;VALUE=DATE:20260603", datetime(2026, 6, 3, 7, tzinfo=UTC), "Yoga", 0),
        ("RECURRENCE-ID:20260603T070000Z\nSUMMARY:X", datetime(2026, 6, 3, 7, tzinfo=UTC), "X", 0),
        ("RECURRENCE-ID;RANGE=THISANDFUTURE;TZID=Europe/Madrid:20260603T090000",
         datetime(2026, 6, 3, 7, tzinfo=UTC), "Yoga", 1),
    ],
)  # fmt: skip
def test_an_override_is_read_with_its_series(
    date: str, original: datetime, title: str, unread: int
):
    override = f"{date}\nDTSTART;TZID=Europe/Madrid:20260603T110000"
    for events in ((SERIES, override), (override, SERIES)):
        read = read_ics(_file("s@x", *events))
        [event] = read.events
        [found] = event.overrides
        assert (found.original_start, found.title) == (original, title)
        assert found.starts_at == datetime(2026, 6, 3, 9, tzinfo=UTC)
        assert len(read.unread) == unread


def test_an_unreadable_override_costs_neither_its_series_nor_the_others():
    good = f"{SECOND}\nDTSTART:20260608T100000Z"
    read = read_ics(_file("s@x", SERIES, good, "RECURRENCE-ID:20260609T090000Z\nDTSTART:soon"))
    assert [len(event.overrides) for event in read.events] == [1]
    assert read.unread == ["s@x"]
    # Without a readable series, its dates aren't taken for the whole of it.
    broken = read_ics(_file("s@x", "DTSTART:soon\nRRULE:FREQ=DAILY", good))
    assert broken.events == [] and broken.unread == ["s@x"]


def test_the_latest_revision_of_an_override_counts():
    dates = [f"{SECOND}\nSUMMARY:{n}\nSEQUENCE:{n}\nDTSTART:20260608T100000Z" for n in (2, 3, 1)]
    [event] = read_ics(_file("s@x", SERIES, *dates)).events
    assert [each.title for each in event.overrides] == ["3"]


def test_a_date_of_a_document_with_a_million_folds_is_changed_in_step_with_its_size():
    pieces = "DESCRIPTION:a\n" + " b\n" * 1_000_000
    document = _file("s@x", f"{SERIES}\n{pieces.rstrip()}", *(
        f"RECURRENCE-ID:202607{day:02d}T070000Z\nDTSTART:202607{day:02d}T100000Z"
        for day in range(1, 31)
    ))  # fmt: skip
    start = datetime(2026, 6, 3, 7, tzinfo=UTC)
    before = Override(start, "Yoga", None, None, start, start, "Europe/Madrid", False)
    after = Override(start, "Later", None, None, start + HOUR, start + HOUR, "Europe/Madrid", False)
    changed = with_date(document, "s@x", before, after)
    assert changed is not None and changed.count(pieces) == 2
    assert with_date(changed, "s@x", before, after) is None
