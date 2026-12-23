"""What a CalDAV sync costs as the collection grows, and what it skips for unchanged copies."""

from __future__ import annotations

import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from icalendar import Event as IEvent
from sqlalchemy import event as sql_events

from core.db import init_db, make_engine
from core.vault import Vault
from services.calendar import CalendarService, CalendarView, ics
from services.calendar.caldav import CalDavSync, SyncResult
from services.calendar.cancellations import Series
from services.calendar.rules import parse_rule
from tests.test_caldav_sync import (
    OWNER,
    REMOTE_URL,
    FakeRemoteCalendar,
    FakeRemoteObject,
)


async def new_service() -> CalendarService:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    return CalendarService(engine, vault)


async def bound_calendar(service: CalendarService) -> CalendarView:
    return await service.create_calendar(
        OWNER, "Remote", caldav_url=REMOTE_URL, caldav_username="operator", caldav_password="pw"
    )


def _remote_document(uid: str, summary: str) -> str:
    return (
        "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Remote//EN\nBEGIN:VEVENT\n"
        f"UID:{uid}\nSUMMARY:{summary}\n"
        "DTSTART:20260608T090000Z\nDTEND:20260608T100000Z\nEND:VEVENT\nEND:VCALENDAR\n"
    )


def _objects(count: int) -> list[FakeRemoteObject]:
    return [
        FakeRemoteObject(_remote_document(f"{n}@remote", f"Event {n}"), f"{REMOTE_URL}{n}.ics")
        for n in range(count)
    ]


async def _synced(objects: list[FakeRemoteObject]):
    service = await new_service()
    calendar = await bound_calendar(service)
    remote = FakeRemoteCalendar(objects)
    sync = CalDavSync(service, connector=remote.connector)
    _ = await sync.sync(OWNER, calendar.id)
    return service, calendar, sync


def _count_queries(service: CalendarService) -> list[str]:
    statements: list[str] = []

    def record(_conn: object, _cursor: object, statement: str, *_rest: object) -> None:
        statements.append(statement)

    sql_events.listen(service.engine, "before_cursor_execute", record)
    return statements


def _count_parses(monkeypatch: pytest.MonkeyPatch) -> list[bytes | str]:
    parsed: list[bytes | str] = []
    real = ics.read_components

    def counted(data: bytes | str) -> list[IEvent]:
        parsed.append(data)
        return real(data)

    monkeypatch.setattr(ics, "read_components", counted)
    return parsed


async def test_queries_do_not_grow_with_the_number_of_unchanged_objects():
    costs: list[int] = []
    for count in (2, 12):
        service, calendar, sync = await _synced(_objects(count))
        statements = _count_queries(service)
        _ = await sync.sync(OWNER, calendar.id)
        costs.append(len(statements))
    assert costs[0] == costs[1]


async def test_an_unchanged_plain_event_is_not_parsed(monkeypatch: pytest.MonkeyPatch):
    objects = _objects(3)
    service, calendar, sync = await _synced(objects)
    parsed = _count_parses(monkeypatch)

    second = await sync.sync(OWNER, calendar.id)

    assert parsed == []
    assert second == SyncResult()
    assert len(await service.list_events(OWNER, calendar.id)) == 3

    objects[0].etag = "etag-2"
    third = await sync.sync(OWNER, calendar.id)
    assert (len(parsed), third.pulled_updated) == (1, 1)


@pytest.mark.parametrize(
    "extra",
    [
        "RRULE:FREQ=DAILY\nEXDATE:nonsense",
        "END:VEVENT\nBEGIN:VEVENT\nSUMMARY:no start\nUID:other@remote",
    ],
)
async def test_an_unchanged_copy_with_something_unread_is_still_reported(extra: str):
    document = _remote_document("a@remote", "Kickoff").replace("END:VEVENT", f"{extra}\nEND:VEVENT")
    service, calendar, sync = await _synced([FakeRemoteObject(document, f"{REMOTE_URL}a.ics")])

    second = await sync.sync(OWNER, calendar.id)

    assert second == SyncResult(skipped=1)
    assert len(await service.list_events(OWNER, calendar.id)) == 1


async def test_a_uid_listed_twice_makes_one_event():
    objects = [
        FakeRemoteObject(_remote_document("a@remote", "First"), f"{REMOTE_URL}a.ics"),
        FakeRemoteObject(_remote_document("a@remote", "Second"), f"{REMOTE_URL}b.ics"),
    ]
    service = await new_service()
    calendar = await bound_calendar(service)
    remote = FakeRemoteCalendar(objects)

    result = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)

    assert (result.pulled_created, result.pulled_updated) == (1, 1)
    [event] = await service.list_events(OWNER, calendar.id)
    assert (event.title, event.remote_href) == ("Second", f"{REMOTE_URL}b.ics")


def test_a_series_parses_its_rule_once(monkeypatch: pytest.MonkeyPatch):
    parsed: list[str] = []

    def counted(rule: str, dtstart: datetime, *, all_day: bool):
        parsed.append(rule)
        return parse_rule(rule, dtstart, all_day=all_day)

    monkeypatch.setattr("services.calendar.cancellations.parse_rule", counted)
    series = Series(datetime(2026, 6, 1, 9, tzinfo=UTC), "UTC", False, "FREQ=DAILY;COUNT=3")

    assert list(series.starts()) == list(series.starts())
    assert len(list(series.starts())) == 3
    assert parsed == ["FREQ=DAILY;COUNT=3"]
