"""Calendars in a backup, and that a restored one syncs without uploading anything twice."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from services.calendar import CalendarService
from services.calendar.caldav import CalDavSync

from .test_backup_threads import OWNER, Host, host
from .test_caldav_sync import REMOTE_URL, FakeRemoteCalendar

NINE = datetime(2026, 6, 8, 9, tzinfo=UTC)
TEN = datetime(2026, 6, 8, 10, tzinfo=UTC)


def _calendars(on: Host) -> CalendarService:
    return CalendarService(on.engine, on.vault)


async def _event(calendars: CalendarService, calendar_id: str, title: str) -> str:
    event = await calendars.create_event(
        OWNER, calendar_id, title=title, starts_at=NINE, ends_at=TEN, rrule="FREQ=WEEKLY"
    )
    return event.uid


async def _synced(calendars: CalendarService, name: str = "Work") -> str:
    created = await calendars.create_calendar(
        OWNER, name, caldav_url=REMOTE_URL, caldav_username="operator", caldav_password="hunter2"
    )
    return created.id


async def test_calendars_and_events_round_trip(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        calendars = _calendars(source)
        home = await calendars.create_calendar(OWNER, "Home", tone="info")
        _ = await _event(calendars, home.id, "Bins out")

        report = await target.restore(await source.export())

        assert report.imported["calendar"] == 2
        assert await _calendars(target).list_events(OWNER) == await calendars.list_events(OWNER)
        [restored] = await _calendars(target).list_calendars(OWNER)
        assert (restored.name, restored.tone) == ("Home", "info")

        again = await target.restore(await source.export())
        assert again.imported["calendar"] == 0
        assert again.skipped["calendar"] == 2


async def test_events_join_the_calendar_of_the_same_name_here(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        theirs = await _calendars(source).create_calendar(OWNER, "Home")
        _ = await _event(_calendars(source), theirs.id, "Bins out")
        ours = await _calendars(target).create_calendar(OWNER, "Home")

        _ = await target.restore(await source.export())

        [event] = await _calendars(target).list_events(OWNER)
        assert event.calendar_id == ours.id


async def test_a_local_calendar_never_joins_a_synced_one_of_the_same_name(tmp_path: Path):
    """Its events would be uploaded to a server they were never on."""
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        theirs = await _calendars(source).create_calendar(OWNER, "Work")
        _ = await _event(_calendars(source), theirs.id, "Private lunch")
        ours = await _synced(_calendars(target))

        _ = await target.restore(await source.export())

        assert await _calendars(target).list_events(OWNER, ours) == []
        assert len(await _calendars(target).list_calendars(OWNER)) == 2


async def test_a_restored_synced_calendar_uploads_nothing_again(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        remote = FakeRemoteCalendar([])
        synced = await _synced(_calendars(source))
        _ = await _event(_calendars(source), synced, "Standup")
        first = await CalDavSync(_calendars(source), connector=remote.connector).sync(OWNER, synced)
        assert first.pushed == 1

        _ = await target.restore(await source.export())
        result = await CalDavSync(_calendars(target), connector=remote.connector).sync(
            OWNER, synced
        )

        assert result.pushed == 0
        assert result.pulled_created == 0
        assert len(remote.stored) == 1
        # The credentials came along, sealed under this host's key.
        assert remote.opened_with[-1] == (REMOTE_URL, "operator", "hunter2")


async def test_an_event_uploaded_after_the_backup_is_not_uploaded_again(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        remote = FakeRemoteCalendar([])
        synced = await _synced(_calendars(source))
        _ = await _event(_calendars(source), synced, "Standup")
        envelope = await source.export()
        _ = await CalDavSync(_calendars(source), connector=remote.connector).sync(OWNER, synced)

        _ = await target.restore(envelope)
        result = await CalDavSync(_calendars(target), connector=remote.connector).sync(
            OWNER, synced
        )

        assert result.pushed == 0
        assert len(remote.stored) == 1
        assert len(await _calendars(target).list_events(OWNER)) == 1


async def test_two_hosts_on_one_collection_end_with_one_calendar(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        remote = FakeRemoteCalendar([])
        theirs = await _synced(_calendars(source), "Work")
        ours = await _synced(_calendars(target), "Office")
        _ = await _event(_calendars(source), theirs, "Standup")
        _ = await CalDavSync(_calendars(source), connector=remote.connector).sync(OWNER, theirs)
        _ = await CalDavSync(_calendars(target), connector=remote.connector).sync(OWNER, ours)

        report = await target.restore(await source.export())

        assert report.imported["calendar"] == 0
        assert [c.name for c in await _calendars(target).list_calendars(OWNER)] == ["Office"]
        assert len(await _calendars(target).list_events(OWNER)) == 1
