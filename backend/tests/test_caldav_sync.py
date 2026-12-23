"""CalDAV sync (`CAL-2`): reconcile behaviour over a faked collection.

The protocol client, including its SSRF guard, is covered in `test_caldav_client.py`.
"""

from __future__ import annotations

import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self, override

import pytest
from sqlmodel import Session

from core.db import init_db, make_engine
from core.exceptions import SSRFError
from core.vault import Vault
from models.calendar import CalendarEvent
from services.calendar import CalendarService, EventView
from services.calendar.caldav import CalDavSync
from services.calendar.dav import CHANGED, DavError, DavGone, DavRefused, RemoteListing
from services.calendar.ics import export_ics
from services.calendar.remote import RemoteCalendar, failure_reason

OWNER = "operator"
REMOTE_URL = "https://dav.example.com/calendars/operator/personal/"


async def _service() -> CalendarService:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    return CalendarService(engine, vault)


class FakeRemoteObject:
    def __init__(self, data: str, href: str, etag: str | None = "etag-1") -> None:
        self.data: str = data
        self.url: str = href
        self.etag: str | None = etag


class FakeRemoteCalendar(RemoteCalendar):
    """A stand-in CalDAV collection that records the credentials it was opened with."""

    def __init__(self, objects: list[FakeRemoteObject]) -> None:
        self.stored: list[FakeRemoteObject] = objects
        self.replaced: list[str] = []
        #: What a fetch or a deletion raises.
        self.failure: Exception | None = None
        #: Whether a replacement answers with the new etag, as some servers don't.
        self.tells_etags: bool = True
        self.opened_with: list[tuple[str, str | None, str | None]] = []

    def connector(self, url: str, username: str | None, password: str | None) -> Self:
        self.opened_with.append((url, username, password))
        return self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    @override
    async def objects(self, limit: int) -> RemoteListing:
        listed = [(obj.data, obj.url, obj.etag) for obj in self.stored]
        return RemoteListing(listed[:limit], truncated=len(listed) > limit)

    @override
    async def put(self, uid: str, ics: str) -> tuple[str, str | None]:
        saved = FakeRemoteObject(ics, f"{REMOTE_URL}{uid}.ics", "etag-pushed")
        self.stored.append(saved)
        return saved.url, saved.etag

    @override
    async def fetch(self, href: str) -> tuple[str, str | None]:
        if self.failure is not None:
            raise self.failure
        obj = next((obj for obj in self.stored if obj.url == href), None)
        if obj is None:
            raise DavGone("gone")
        return obj.data, obj.etag

    @override
    async def replace(self, href: str, ics: str, etag: str | None) -> str | None:
        [obj] = [obj for obj in self.stored if obj.url == href]
        if etag != obj.etag:
            raise DavRefused(CHANGED)
        obj.data = ics
        obj.etag = f"{obj.etag}+" if obj.etag else None
        self.replaced.append(ics)
        return obj.etag if self.tells_etags else None

    @override
    async def delete(self, href: str, etag: str | None) -> None:
        if self.failure is not None:
            raise self.failure
        self.stored = [obj for obj in self.stored if obj.url != href]

    @override
    async def move(self, href: str, etag: str | None, uid: str, collection: str) -> str | None:
        return None

    @override
    async def own_addresses(self) -> set[str]:
        return set()

    @override
    def address_for(self, uid: str) -> str:
        return f"{REMOTE_URL}{uid}.ics"


class RefusingRemoteCalendar(FakeRemoteCalendar):
    @override
    async def put(self, uid: str, ics: str) -> tuple[str, str | None]:
        raise DavRefused("the server said no")


class UnreachableOnPushRemoteCalendar(FakeRemoteCalendar):
    def __init__(self, objects: list[FakeRemoteObject]) -> None:
        super().__init__(objects)
        self.puts: int = 0

    @override
    async def put(self, uid: str, ics: str) -> tuple[str, str | None]:
        self.puts += 1
        raise DavError("could not reach the CalDAV server: timed out")


def _remote_document(uid: str, summary: str, hour: int = 9) -> str:
    return f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Remote//EN
BEGIN:VEVENT
UID:{uid}
SUMMARY:{summary}
DTSTART:20260608T{hour:02d}0000Z
DTEND:20260608T{hour + 1:02d}0000Z
END:VEVENT
END:VCALENDAR
"""


async def _bound_calendar(service: CalendarService, *, read_only: bool = False):
    return await service.create_calendar(
        OWNER,
        "Remote",
        caldav_url=REMOTE_URL,
        caldav_username="operator",
        caldav_password="hunter2",
        read_only=read_only,
    )


async def _local_event(service: CalendarService, calendar_id: str, title: str) -> None:
    _ = await service.create_event(
        OWNER, calendar_id, title=title, starts_at=datetime(2026, 6, 8, 9, tzinfo=UTC)
    )


async def test_pull_creates_local_events():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar(
        [FakeRemoteObject(_remote_document("a@remote", "Kickoff"), f"{REMOTE_URL}a.ics")]
    )

    result = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)

    assert result.pulled_created == 1
    stored = await service.list_events(OWNER, calendar.id)
    assert [event.title for event in stored] == ["Kickoff"]
    assert stored[0].remote_href == f"{REMOTE_URL}a.ics"
    assert stored[0].remote_etag == "etag-1"


async def test_the_remote_is_opened_once_with_the_decrypted_credentials():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar([])
    await _local_event(service, calendar.id, "Local only")

    _ = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)

    assert remote.opened_with == [(REMOTE_URL, "operator", "hunter2")]


async def test_a_second_sync_skips_objects_whose_etag_is_unchanged():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar(
        [FakeRemoteObject(_remote_document("a@remote", "Kickoff"), f"{REMOTE_URL}a.ics")]
    )
    sync = CalDavSync(service, connector=remote.connector)

    _ = await sync.sync(OWNER, calendar.id)
    second = await sync.sync(OWNER, calendar.id)

    assert (second.pulled_created, second.pulled_updated) == (0, 0)


async def test_a_changed_etag_pulls_the_update_in():
    service = await _service()
    calendar = await _bound_calendar(service)
    obj = FakeRemoteObject(_remote_document("a@remote", "Kickoff"), f"{REMOTE_URL}a.ics")
    remote = FakeRemoteCalendar([obj])
    sync = CalDavSync(service, connector=remote.connector)
    _ = await sync.sync(OWNER, calendar.id)

    obj.data = _remote_document("a@remote", "Kickoff (moved)", hour=14)
    obj.etag = "etag-2"
    result = await sync.sync(OWNER, calendar.id)

    assert result.pulled_updated == 1
    stored = (await service.list_events(OWNER, calendar.id))[0]
    assert stored.title == "Kickoff (moved)"
    assert stored.starts_at == datetime(2026, 6, 8, 14, tzinfo=UTC)


async def test_local_events_are_pushed_once_and_then_recognized():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar([])
    await _local_event(service, calendar.id, "Local only")
    sync = CalDavSync(service, connector=remote.connector)

    first = await sync.sync(OWNER, calendar.id)
    assert first.pushed == 1
    assert (await service.list_events(OWNER, calendar.id))[0].remote_href is not None

    second = await sync.sync(OWNER, calendar.id)
    assert second.pushed == 0
    assert len(remote.stored) == 1


async def test_a_read_only_calendar_never_pushes():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar([])
    await _local_event(service, calendar.id, "Local only")
    _ = await service.update_calendar(OWNER, calendar.id, read_only=True)

    result = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)

    assert result.pushed == 0
    assert remote.stored == []


async def test_an_event_the_server_dropped_is_removed_locally():
    service = await _service()
    calendar = await _bound_calendar(service, read_only=True)
    obj = FakeRemoteObject(_remote_document("a@remote", "Kickoff"), f"{REMOTE_URL}a.ics")
    remote = FakeRemoteCalendar([obj])
    sync = CalDavSync(service, connector=remote.connector)
    _ = await sync.sync(OWNER, calendar.id)

    remote.stored.clear()
    result = await sync.sync(OWNER, calendar.id)

    assert result.removed_locally == 1
    assert await service.list_events(OWNER, calendar.id) == []


async def test_a_truncated_listing_removes_nothing(monkeypatch: pytest.MonkeyPatch):
    """A listing cut at the cap covers only the front of the collection, so every local
    event past the cut would otherwise be deleted on every sync."""
    service = await _service()
    calendar = await _bound_calendar(service, read_only=True)
    remote = FakeRemoteCalendar(
        [
            FakeRemoteObject(_remote_document(f"{uid}@remote", uid), f"{REMOTE_URL}{uid}.ics")
            for uid in ("a", "b", "c")
        ]
    )
    sync = CalDavSync(service, connector=remote.connector)
    _ = await sync.sync(OWNER, calendar.id)
    assert len(await service.list_events(OWNER, calendar.id)) == 3

    # The server still has all three; only the cap shrinks.
    monkeypatch.setattr("services.calendar.caldav.MAX_REMOTE_OBJECTS", 2)
    result = await sync.sync(OWNER, calendar.id)

    assert result.removed_locally == 0
    assert len(await service.list_events(OWNER, calendar.id)) == 3


async def test_an_unreadable_object_is_skipped_and_removes_nothing():
    """Its UIDs are unknown, so a local copy of it can't be judged gone from the server."""
    service = await _service()
    calendar = await _bound_calendar(service, read_only=True)
    good = FakeRemoteObject(_remote_document("a@remote", "Kickoff"), f"{REMOTE_URL}a.ics")
    remote = FakeRemoteCalendar([good])
    sync = CalDavSync(service, connector=remote.connector)
    _ = await sync.sync(OWNER, calendar.id)

    good.data = "not a calendar"
    late = FakeRemoteObject(_remote_document("b@remote", "Review"), f"{REMOTE_URL}b.ics")
    remote.stored.append(late)
    result = await sync.sync(OWNER, calendar.id)

    assert (result.skipped, result.pulled_created, result.removed_locally) == (1, 1, 0)
    titles = sorted(event.title for event in await service.list_events(OWNER, calendar.id))
    assert titles == ["Kickoff", "Review"]


async def test_a_purely_local_event_survives_a_sync_that_does_not_mention_it():
    """Absence upstream says nothing about an event that was never pushed there."""
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar([])
    await _local_event(service, calendar.id, "Mine alone")
    _ = await service.update_calendar(OWNER, calendar.id, read_only=True)

    result = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)

    assert result.removed_locally == 0
    assert len(await service.list_events(OWNER, calendar.id)) == 1


async def test_a_refused_upload_is_skipped_not_fatal():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = RefusingRemoteCalendar([])
    await _local_event(service, calendar.id, "Unwanted")

    result = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)

    assert result.pushed == 0
    assert len(await service.list_events(OWNER, calendar.id)) == 1


async def test_an_unreachable_server_stops_the_push_at_the_first_event():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = UnreachableOnPushRemoteCalendar([])
    for title in ("One", "Two", "Three"):
        await _local_event(service, calendar.id, title)

    with pytest.raises(DavError, match="could not reach"):
        _ = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)

    assert remote.puts == 1
    assert (await service.get_calendar(OWNER, calendar.id)).last_synced_at is None


async def test_a_pushed_event_round_trips_through_the_ics_layer():
    """A pushed recurring event carries its rule and its zone, not a flattened instant."""
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar([])
    event = await service.create_event(
        OWNER,
        calendar.id,
        title="Standup",
        starts_at=datetime(2026, 6, 8, 7, tzinfo=UTC),
        timezone="Europe/Madrid",
        rrule="FREQ=DAILY",
    )

    _ = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)

    uploaded = remote.stored[0].data
    assert "RRULE:FREQ=DAILY" in uploaded
    assert "TZID=Europe/Madrid" in uploaded
    assert export_ics([event]).decode().splitlines()[0] == uploaded.splitlines()[0]


def _series(start: str, *exdates: str) -> str:
    cancelled = "".join(f"EXDATE;TZID=Europe/Madrid:{stamp}\n" for stamp in exdates)
    return f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Remote//EN
BEGIN:VEVENT
UID:s@remote
SUMMARY:Standup
DTSTART;TZID=Europe/Madrid:{start}
DURATION:PT15M
RRULE:FREQ=DAILY
{cancelled}END:VEVENT
END:VCALENDAR
"""


async def test_the_servers_cancellations_replace_the_local_ones():
    service = await _service()
    calendar = await _bound_calendar(service)
    obj = FakeRemoteObject(
        _series("20260601T090000", "20260603T090000", "20260604T090000"), f"{REMOTE_URL}s.ics"
    )
    sync = CalDavSync(service, connector=FakeRemoteCalendar([obj]).connector)
    _ = await sync.sync(OWNER, calendar.id)
    event = (await service.list_events(OWNER, calendar.id))[0]
    assert event.exdates == ["2026-06-03T07:00:00+00:00", "2026-06-04T07:00:00+00:00"]

    # The server moved the series and kept only one of the two cancellations.
    obj.data = _series("20260601T100000", "20260604T100000")
    obj.etag = "etag-2"
    _ = await sync.sync(OWNER, calendar.id)
    assert (await service.get_event(OWNER, event.id)).exdates == ["2026-06-04T08:00:00+00:00"]


async def test_a_deleted_event_goes_from_the_server_and_stays_gone():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar(
        [FakeRemoteObject(_series("20260601T090000"), f"{REMOTE_URL}s.ics")]
    )
    sync = CalDavSync(service, connector=remote.connector)
    _ = await sync.sync(OWNER, calendar.id)
    event = (await service.list_events(OWNER, calendar.id))[0]

    await sync.delete_event(OWNER, event.id)
    result = await sync.sync(OWNER, calendar.id)

    assert remote.stored == []
    assert result.pulled_created == 0
    assert await service.list_events(OWNER, calendar.id) == []


async def test_an_event_from_a_read_only_calendar_cannot_be_deleted():
    service, remote, sync, event = await _synced_series(read_only=True)

    with pytest.raises(ValueError, match="read-only"):
        await sync.delete_event(OWNER, event.id)
    with pytest.raises(ValueError, match="read-only"):
        _ = await sync.cancel_occurrence(OWNER, event.id, _nine(2))
    assert len(remote.stored) == 1 and remote.replaced == []
    assert (await service.get_event(OWNER, event.id)).exdates == []


def _nine(day: int) -> datetime:
    """09:00 in Madrid on a day of June 2026."""
    return datetime(2026, 6, day, 7, tzinfo=UTC)


async def _synced_series(
    *exdates: str, etag: str | None = "etag-1", read_only: bool = False
) -> tuple[CalendarService, FakeRemoteCalendar, CalDavSync, EventView]:
    """A daily series on a server, pulled in once."""
    service = await _service()
    calendar = await _bound_calendar(service, read_only=read_only)
    remote = FakeRemoteCalendar(
        [FakeRemoteObject(_series("20260601T090000", *exdates), f"{REMOTE_URL}s.ics", etag)]
    )
    sync = CalDavSync(service, connector=remote.connector)
    _ = await sync.sync(OWNER, calendar.id)
    [event] = await service.list_events(OWNER, calendar.id)
    return service, remote, sync, event


@pytest.mark.parametrize("etag", ["etag-1", None])
@pytest.mark.parametrize("tells_etags", [True, False])
async def test_cancelled_occurrences_reach_the_server_and_survive_a_sync(
    etag: str | None, tells_etags: bool
):
    service, remote, sync, event = await _synced_series(etag=etag)
    remote.tells_etags = tells_etags

    for day in (2, 4):
        _ = await sync.cancel_occurrence(OWNER, event.id, _nine(day))

    expected = _series("20260601T090000", "20260602T090000", "20260604T090000")
    assert remote.stored[0].data == expected
    for _ in range(2):
        _ = await sync.sync(OWNER, event.calendar_id)
        stored = await service.get_event(OWNER, event.id)
        assert stored.exdates == [_nine(2).isoformat(), _nine(4).isoformat()]
        assert stored.remote_exdates == stored.exdates


@pytest.mark.parametrize(
    "failure", [DavError("could not reach the CalDAV server"), SSRFError("did not resolve")]
)
async def test_a_failed_deletion_changes_nothing_here(failure: Exception):
    service, remote, sync, event = await _synced_series()
    remote.failure = failure

    with pytest.raises(type(failure)):
        _ = await sync.cancel_occurrence(OWNER, event.id, _nine(2))
    with pytest.raises(type(failure)):
        await sync.delete_event(OWNER, event.id)

    assert await service.get_event(OWNER, event.id) == event


async def test_an_occurrence_of_a_series_changed_on_the_server_is_not_cancelled():
    service, remote, sync, event = await _synced_series()
    remote.stored[0].etag = "etag-2"

    with pytest.raises(DavRefused, match="changed on the server; sync, then try again"):
        _ = await sync.cancel_occurrence(OWNER, event.id, _nine(2))
    assert remote.replaced == []
    assert (await service.get_event(OWNER, event.id)).exdates == []


async def test_a_weak_mark_on_an_equal_etag_is_not_a_change():
    service, remote, sync, event = await _synced_series()
    remote.stored[0].etag = "W/etag-1"

    _ = await sync.cancel_occurrence(OWNER, event.id, _nine(2))
    assert len(remote.replaced) == 1
    assert (await service.get_event(OWNER, event.id)).remote_etag == "W/etag-1+"


async def test_an_occurrence_the_server_does_not_have_is_not_cancelled_here():
    """The series was moved here, and an edit doesn't reach the server."""
    service, remote, sync, event = await _synced_series()
    at = datetime(2026, 6, 1, 12, tzinfo=UTC)
    _ = await service.update_event(OWNER, event.id, starts_at=at, ends_at=at)

    with pytest.raises(DavRefused, match="changed only here"):
        _ = await sync.cancel_occurrence(OWNER, event.id, at.replace(day=2))
    assert remote.replaced == []
    assert (await service.get_event(OWNER, event.id)).exdates == []


async def test_an_occurrence_the_server_already_cancelled_is_not_written_again():
    service, remote, sync, event = await _synced_series("20260602T090000")
    _ = await service.update_event(OWNER, event.id, exdates=[])

    _ = await sync.cancel_occurrence(OWNER, event.id, _nine(2))
    assert remote.replaced == []
    stored = await service.get_event(OWNER, event.id)
    assert (stored.exdates, stored.remote_etag) == ([_nine(2).isoformat()], "etag-1")


async def test_an_occurrence_of_a_series_never_pushed_is_cancelled_without_the_server():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar([])
    sync = CalDavSync(service, connector=remote.connector)
    event = await service.create_event(
        OWNER, calendar.id, title="Mine", starts_at=_nine(1), rrule="FREQ=DAILY"
    )

    _ = await sync.cancel_occurrence(OWNER, event.id, _nine(2))
    assert remote.opened_with == []

    _ = await sync.sync(OWNER, calendar.id)
    stored = await service.get_event(OWNER, event.id)
    assert stored.remote_exdates == stored.exdates == [_nine(2).isoformat()]


@pytest.mark.parametrize("etag", ["etag-1", None])
async def test_a_sync_keeps_what_was_cancelled_only_here_and_honours_the_server(etag: str | None):
    service, remote, sync, event = await _synced_series("20260603T090000", etag=etag)
    # As a cancellation made before they reached the server.
    _ = await service.cancel_occurrence(OWNER, event.id, _nine(2))

    # The server brings the 3rd back, cancels the 5th, and moves the series an hour later.
    remote.stored[0].data = _series("20260601T100000", "20260605T100000")
    remote.stored[0].etag = etag and "etag-2"
    _ = await sync.sync(OWNER, event.calendar_id)

    stored = await service.get_event(OWNER, event.id)
    assert stored.exdates == ["2026-06-05T08:00:00+00:00", "2026-06-02T08:00:00+00:00"]
    assert stored.remote_exdates == ["2026-06-05T08:00:00+00:00"]


async def test_a_series_stored_without_the_servers_dates_learns_them_from_an_unchanged_copy():
    service, remote, sync, event = await _synced_series("20260603T090000")
    _ = await service.cancel_occurrence(OWNER, event.id, _nine(2))
    with Session(service.engine) as session:
        row = session.get_one(CalendarEvent, event.id)
        row.remote_exdates = None
        session.add(row)
        session.commit()

    result = await sync.sync(OWNER, event.calendar_id)
    assert result.pulled_updated == 0
    remote.stored[0].data = _series("20260601T090000")
    remote.stored[0].etag = "etag-2"
    _ = await sync.sync(OWNER, event.calendar_id)

    assert (await service.get_event(OWNER, event.id)).exdates == [_nine(2).isoformat()]


async def test_an_override_never_replaces_its_series():
    """Its own `VEVENT` carries the series' UID."""
    override = """BEGIN:VEVENT
UID:s@remote
RECURRENCE-ID;TZID=Europe/Madrid:20260603T090000
SUMMARY:Moved
DTSTART;TZID=Europe/Madrid:20260603T110000
END:VEVENT
"""
    series = _series("20260601T090000")
    for document in (
        series.replace("BEGIN:VEVENT\n", f"{override}BEGIN:VEVENT\n"),
        series.replace("END:VCALENDAR", f"{override}END:VCALENDAR"),
    ):
        service = await _service()
        calendar = await _bound_calendar(service)
        remote = FakeRemoteCalendar([FakeRemoteObject(document, f"{REMOTE_URL}s.ics", None)])
        sync = CalDavSync(service, connector=remote.connector)
        _ = await sync.sync(OWNER, calendar.id)
        _ = await sync.sync(OWNER, calendar.id)
        [event] = await service.list_events(OWNER, calendar.id)
        assert (event.title, event.rrule) == ("Standup", "FREQ=DAILY")


async def test_a_calendar_linked_elsewhere_forgets_where_its_events_were():
    service, _, sync, event = await _synced_series()
    calendar_id = event.calendar_id

    _ = await service.update_calendar(OWNER, calendar_id, caldav_url=REMOTE_URL.rstrip("/"))
    assert (await service.get_event(OWNER, event.id)).remote_href is not None

    _ = await service.update_calendar(OWNER, calendar_id, caldav_url="https://new.example/cal/")
    moved = await service.get_event(OWNER, event.id)
    assert (moved.remote_href, moved.remote_etag, moved.remote_exdates) == ("", None, None)

    _ = await sync.sync(OWNER, calendar_id)
    linked = await service.get_event(OWNER, event.id)
    assert (linked.remote_href, linked.remote_etag) == (f"{REMOTE_URL}s.ics", "etag-1")


async def test_a_never_pushed_event_is_deleted_without_the_server():
    service = await _service()
    calendar = await _bound_calendar(service)
    await _local_event(service, calendar.id, "Mine alone")
    remote = FakeRemoteCalendar([])
    event = (await service.list_events(OWNER, calendar.id))[0]

    await CalDavSync(service, connector=remote.connector).delete_event(OWNER, event.id)

    assert remote.opened_with == []
    assert await service.list_events(OWNER, calendar.id) == []


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            DavError("listing the calendar failed: HTTP 401"),
            "listing the calendar failed: HTTP 401",
        ),
        (
            DavError("redirected to https://op:hunter2@dav.example.com:8443/x?t=hunter2 instead"),
            "redirected to https://dav.example.com:8443/x instead",
        ),
        (DavError("could not reach https://op:hunter/2@dav.example.com/"), "an unreadable address"),
        (SSRFError("refused to fetch 'https://op:hunter2@h/': host 'h' did not resolve"), "found"),
        (RuntimeError("hunter2"), "something unexpected"),
    ],
)
def test_a_failure_reason_never_carries_a_secret(error: Exception, reason: str):
    told = failure_reason(error)
    assert reason in told
    assert "hunter" not in told


async def test_an_unbound_calendar_cannot_sync():
    service = await _service()
    calendar = await service.create_calendar(OWNER, "Local only")
    remote = FakeRemoteCalendar([])

    with pytest.raises(ValueError):
        _ = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)


async def test_sync_stamps_the_calendar():
    service = await _service()
    calendar = await _bound_calendar(service)
    remote = FakeRemoteCalendar([])
    assert calendar.last_synced_at is None

    _ = await CalDavSync(service, connector=remote.connector).sync(OWNER, calendar.id)

    assert (await service.get_calendar(OWNER, calendar.id)).last_synced_at is not None
