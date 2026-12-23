"""The text an edit writes to a server's copy, and how often that copy is parsed for it."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from icalendar import Event as IEvent

from services.calendar import ics, ics_document
from services.calendar.caldav import CalDavSync
from tests.test_caldav_sync import OWNER, REMOTE_URL, FakeRemoteCalendar, FakeRemoteObject
from tests.test_ds_p5_cal_sync import bound_calendar, new_service

_HEAD = "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Remote//EN\nBEGIN:VEVENT\nUID:a@remote\n"
_TAIL = "END:VEVENT\nEND:VCALENDAR\n"
_TIMES = "DTSTART:20260601T090000Z\nDTEND:20260601T100000Z\n"
_SINGLE = f"{_HEAD}SUMMARY:Kickoff\nX-KEPT:yes\n{_TIMES}{_TAIL}"
_DAILY = f"{_HEAD}SUMMARY:Kickoff\n{_TIMES}RRULE:FREQ=DAILY;COUNT=5\n{_TAIL}"


def _nine(day: int) -> datetime:
    return datetime(2026, 6, day, 9, tzinfo=UTC)


async def _synced(document: str):
    service = await new_service()
    calendar = await bound_calendar(service)
    remote = FakeRemoteCalendar([FakeRemoteObject(document, f"{REMOTE_URL}a.ics")])
    sync = CalDavSync(service, connector=remote.connector)
    _ = await sync.sync(OWNER, calendar.id)
    [event] = await service.list_events(OWNER, calendar.id)
    return remote, sync, event


def _written(remote: FakeRemoteCalendar) -> str:
    lines = remote.stored[0].data.splitlines(keepends=True)
    return "".join(line for line in lines if not line.startswith("DTSTAMP")).replace("\r", "")


async def test_an_edit_of_a_single_event_writes_the_same_text():
    remote, sync, event = await _synced(_SINGLE)

    _ = await sync.update_event(OWNER, event.id, title="Review", starts_at=_nine(2))

    changed = "SUMMARY:Review\nX-KEPT:yes\n"
    times = "DTSTART:20260602T090000Z\nSEQUENCE:1\nDTEND:20260602T100000Z\n"
    assert _written(remote) == _HEAD + changed + times + _TAIL


async def test_a_change_to_one_date_writes_the_same_text():
    remote, sync, event = await _synced(_DAILY)

    _ = await sync.change_occurrence(OWNER, event.id, _nine(3), title="Moved", starts_at=_nine(9))

    series = f"{_HEAD}SUMMARY:Kickoff\n{_TIMES}RRULE:FREQ=DAILY;COUNT=5\nEND:VEVENT\n"
    named = "BEGIN:VEVENT\nUID:a@remote\nRECURRENCE-ID:20260603T090000Z\nSUMMARY:Moved\n"
    times = "DTSTART:20260609T090000Z\nSEQUENCE:1\nDTEND:20260609T100000Z\n"
    assert _written(remote) == series + named + times + _TAIL


async def test_a_cancelled_date_writes_the_same_text():
    remote, sync, event = await _synced(_DAILY)

    _ = await sync.cancel_occurrence(OWNER, event.id, _nine(3))

    series = f"{_HEAD}SUMMARY:Kickoff\n{_TIMES}RRULE:FREQ=DAILY;COUNT=5\n"
    assert _written(remote) == series + "EXDATE:20260603T090000Z\n" + _TAIL


@pytest.mark.parametrize("document", [_SINGLE, _DAILY])
async def test_an_edit_parses_each_version_of_the_copy_once(
    document: str, monkeypatch: pytest.MonkeyPatch
):
    remote, sync, event = await _synced(document)
    parsed: list[bytes | str] = []
    real = ics.read_components

    def counted(data: bytes | str) -> list[IEvent]:
        parsed.append(data)
        return real(data)

    monkeypatch.setattr(ics, "read_components", counted)
    monkeypatch.setattr(ics_document, "read_components", counted)

    _ = await sync.update_event(OWNER, event.id, title="Review")

    assert parsed == [document, remote.stored[0].data]
