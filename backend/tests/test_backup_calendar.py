"""Calendars in a backup, and that a restored one syncs without uploading anything twice."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from services.calendar import CalendarService
from services.calendar.caldav import CalDavSync

from ._json import obj
from .test_backup_threads import OWNER, Host, host, payload_of, sealed, table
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


async def test_changed_dates_come_back_with_their_series(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        remote = FakeRemoteCalendar([])
        synced = await _synced(_calendars(source))
        _ = await _event(_calendars(source), synced, "Standup")
        changes = CalDavSync(_calendars(source), connector=remote.connector)
        _ = await changes.sync(OWNER, synced)
        [series] = await _calendars(source).list_events(OWNER)
        moved = NINE + timedelta(days=7, hours=3)
        _ = await changes.change_occurrence(
            OWNER, series.id, NINE + timedelta(days=7), starts_at=moved, title="Review"
        )

        report = await target.restore(await source.export())

        # A changed date is a part of its series, not something counted.
        assert report.imported["calendar"] == 2
        [restored] = await _calendars(target).list_events(OWNER)
        assert [restored] == await _calendars(source).list_events(OWNER)
        assert [(o.title, o.starts_at) for o in restored.overrides] == [("Review", moved)]
        result = await CalDavSync(_calendars(target), connector=remote.connector).sync(
            OWNER, synced
        )
        assert (result.pulled_updated, result.pushed) == (0, 0)


async def test_a_backup_from_before_changed_dates_still_restores(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        calendars = _calendars(source)
        home = await calendars.create_calendar(OWNER, "Home")
        _ = await _event(calendars, home.id, "Bins out")
        payload = payload_of(await source.export())
        section = obj(obj(payload["sections"])["calendar"])
        assert section.pop("CalendarOverride") == []
        for row in table(payload, "calendar", "CalendarEvent"):
            del row["unsure_href"], row["changed_dates_read"]

        report = await target.restore(sealed(payload))

        assert report.imported["calendar"] == 2 and not report.failed["calendar"]
        assert await _calendars(target).list_events(OWNER) == await calendars.list_events(OWNER)


async def test_a_synced_series_from_an_older_backup_gets_its_changed_dates(tmp_path: Path):
    """Its server's copy is unchanged, and the backup says which cancellations that copy has."""
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        remote = FakeRemoteCalendar([])
        synced = await _synced(_calendars(source))
        _ = await _event(_calendars(source), synced, "Standup")
        changes = CalDavSync(_calendars(source), connector=remote.connector)
        _ = await changes.sync(OWNER, synced)
        [series] = await _calendars(source).list_events(OWNER)
        week = timedelta(days=7)
        moved = NINE + week + timedelta(hours=6)
        _ = await changes.change_occurrence(OWNER, series.id, NINE + week, starts_at=moved)
        _ = await changes.cancel_occurrence(OWNER, series.id, NINE + 2 * week)
        payload = payload_of(await source.export())
        _ = obj(obj(payload["sections"])["calendar"]).pop("CalendarOverride")
        for row in table(payload, "calendar", "CalendarEvent"):
            del row["unsure_href"], row["changed_dates_read"]

        _ = await target.restore(sealed(payload))
        syncing = CalDavSync(_calendars(target), connector=remote.connector)
        _ = await syncing.sync(OWNER, synced)

        [restored] = await _calendars(target).list_events(OWNER)
        assert [o.starts_at for o in restored.overrides] == [moved]
        assert restored.changed_dates_read
        assert restored.exdates == [(NINE + 2 * week).isoformat()]


@pytest.mark.parametrize(
    "changed",
    [
        {"starts_at": "9999-12-31T20:00:00", "ends_at": "9999-12-31T21:00:00"},
        {"rrule": "FREQ=DAILY;INTERVAL=0"},
        {"rrule": "FREQ=SECONDLY"},
    ],
)
async def test_an_event_no_calendar_can_show_is_refused_alone(
    tmp_path: Path, changed: dict[str, str]
):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        home = await _calendars(source).create_calendar(OWNER, "Home")
        for title in ("Bins out", "Yoga"):
            _ = await _event(_calendars(source), home.id, title)
        payload = payload_of(await source.export())
        table(payload, "calendar", "CalendarEvent")[0].update(changed)

        report = await target.restore(sealed(payload))

        assert (report.imported["calendar"], report.failed["calendar"]) == (2, 1)
        assert len(await _calendars(target).list_events(OWNER)) == 1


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
