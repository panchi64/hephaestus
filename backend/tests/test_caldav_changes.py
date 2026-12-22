"""The operator's edits and moves, against in-memory CalDAV servers reached through the real
client: what each place holds after a success, a refusal, and an answer that never came."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest

from core.db import init_db, make_engine
from core.vault import Vault
from services.calendar import CalendarService, CalendarView, EventView
from services.calendar.caldav import CalDavSync
from services.calendar.dav import DavCollection, DavError, DavRefused, OutcomeUnknown
from services.calendar.exclusive import CalendarBusy

OWNER = "operator"
ME = "me@x.example"
WORK = "https://dav.example.com/me/work/"
HOME = "https://dav.example.com/me/home/"
ELSEWHERE = "https://other.example.net/me/cal/"
GUESTS = f"ORGANIZER:mailto:{ME}\r\nATTENDEE:mailto:ana@x.example\r\n"
INVITED = f"ORGANIZER:mailto:boss@x.example\r\nATTENDEE:mailto:{ME}\r\n"
ALARM = "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT5M\r\nEND:VALARM\r\n"
NINE = datetime(2026, 6, 1, 9, tzinfo=UTC)

type Rule = Callable[[httpx2.Request], httpx2.Response | None]


def _event(extra: str = ALARM, title: str = "Standup", rule: str = "RRULE:FREQ=DAILY\r\n") -> str:
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:a@remote\r\n"
        + f"SUMMARY:{title}\r\nDTSTART:20260601T090000Z\r\nDURATION:PT1H\r\n{rule}{extra}"
        + "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )


class Gate:
    """Holds one request at the server until it is opened."""

    def __init__(self) -> None:
        self.reached: asyncio.Event = asyncio.Event()
        self.opened: asyncio.Event = asyncio.Event()


@dataclass
class Servers:
    """Every server a test reaches: objects and versions by address."""

    objects: dict[str, tuple[str, int]] = field(default_factory=dict)
    seen: list[tuple[str, str]] = field(default_factory=list)
    #: Methods whose request is carried out and whose answer is lost.
    losing: set[str] = field(default_factory=set)
    #: Whether the servers stay unreachable after a lost answer, until `restore`.
    stay_down: bool = False
    down: bool = False
    #: What the next request of a method waits for, once it has been noticed.
    held: dict[str, Gate] = field(default_factory=dict)
    #: Whether a write is answered without the new etag.
    silent: bool = False
    #: Answers instead of the server when it returns one.
    rule: Rule | None = None

    def put(self, url: str, text: str) -> None:
        self.objects[url] = (text, self.objects.get(url, ("", 0))[1] + 1)

    def text(self, url: str) -> str:
        return self.objects[url][0]

    def lose(self, *methods: str, stay_down: bool) -> None:
        self.losing, self.stay_down = set(methods), stay_down

    def restore(self) -> None:
        self.losing, self.down, self.rule = set(), False, None

    async def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.seen.append((request.method, str(request.url)))
        if self.down:
            raise httpx2.ConnectError("unreachable", request=request)
        gate = self.held.pop(request.method, None)
        if gate is not None:
            gate.reached.set()
            _ = await gate.opened.wait()
        response = (self.rule(request) if self.rule else None) or self._answer(request)
        if request.method in self.losing:
            self.down = self.stay_down
            raise httpx2.ReadTimeout("timed out", request=request)
        return response

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if request.method == "REPORT":
            return httpx2.Response(207, content=self._listing(url))
        held = self.objects.get(url)
        expected = request.headers.get("if-match")
        if expected and (held is None or expected != f'"{held[1]}"'):
            return httpx2.Response(412)
        if request.method == "PUT":
            if request.headers.get("if-none-match") == "*" and held:
                return httpx2.Response(412)
            self.put(url, request.content.decode())
            etag = {} if self.silent else {"ETag": f'"{self.objects[url][1]}"'}
            return httpx2.Response(204, headers=etag)
        if held is None:
            return httpx2.Response(404)
        if request.method == "GET":
            return httpx2.Response(200, text=held[0], headers={"ETag": f'"{held[1]}"'})
        if request.method == "MOVE":
            self.objects[request.headers["destination"]] = held
        del self.objects[url]
        return httpx2.Response(204)

    def _listing(self, collection: str) -> bytes:
        found = "".join(
            f'<d:response><d:href>{url}</d:href><d:propstat><d:prop><d:getetag>"{etag}"'
            + f"</d:getetag><c:calendar-data><![CDATA[{text}]]></c:calendar-data></d:prop>"
            + "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
            for url, (text, etag) in self.objects.items()
            if url.startswith(collection)
        )
        namespaces = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"'
        return f"<d:multistatus {namespaces}>{found}</d:multistatus>".encode()


@dataclass
class Desk:
    """The operator's calendars, and one event on the server of the first."""

    service: CalendarService
    servers: Servers
    sync: CalDavSync
    work: CalendarView

    async def calendar(self, name: str, url: str | None, *, read_only: bool = False) -> str:
        username, password = (ME, "pw") if url else (None, None)
        view = await self.service.create_calendar(
            OWNER,
            name,
            caldav_url=url,
            caldav_username=username,
            caldav_password=password,
            read_only=read_only,
        )
        return view.id

    async def event(self) -> EventView:
        [event] = await self.service.list_events(OWNER)
        return event

    async def where(self) -> list[str]:
        """The names of the calendars that hold the event here."""
        names = {row.id: row.name for row in await self.service.list_calendars(OWNER)}
        return sorted(names[row.calendar_id] for row in await self.service.list_events(OWNER))

    async def sync_all(self) -> None:
        for row in await self.service.list_calendars(OWNER):
            if row.synced:
                _ = await self.sync.sync(OWNER, row.id)


@pytest.fixture(autouse=True)
def no_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def allow(_url: str) -> None:
        return None

    monkeypatch.setattr("services.calendar.dav.assert_public_url", allow)


async def _desk(document: str, *, read_only: bool = False) -> Desk:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    service, servers = CalendarService(engine, vault), Servers()
    servers.put(f"{WORK}a.ics", document)

    def connect(url: str, username: str | None, password: str | None) -> DavCollection:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(servers.handle))
        return DavCollection(url, username, password, client=client)

    work = await service.create_calendar(
        OWNER,
        "Work",
        caldav_url=WORK,
        caldav_username=ME,
        caldav_password="pw",
        read_only=read_only,
    )
    desk = Desk(service, servers, CalDavSync(service, connector=connect), work)
    await desk.sync_all()
    servers.seen.clear()
    return desk


# --- edits ------------------------------------------------------------------


async def test_an_edit_reaches_both_places_and_a_sync_changes_nothing():
    desk = await _desk(_event(GUESTS + ALARM))
    event = await desk.event()
    edited = await desk.sync.update_event(OWNER, event.id, title="Daily", location="Room 1")

    text = desk.servers.text(f"{WORK}a.ics")
    assert "SUMMARY:Daily\r\n" in text and "LOCATION:Room 1\r\n" in text
    assert GUESTS in text and ALARM in text
    assert (edited.title, edited.location) == ("Daily", "Room 1")
    result = await desk.sync.sync(OWNER, event.calendar_id)
    assert result.pulled_updated == 0
    assert await desk.event() == edited


async def test_an_occurrence_can_be_deleted_after_its_series_moved():
    desk = await _desk(_event())
    event = await desk.event()
    _ = await desk.sync.cancel_occurrence(OWNER, event.id, NINE + timedelta(days=2))
    later = NINE + timedelta(hours=1)
    _ = await desk.sync.update_event(
        OWNER, event.id, starts_at=later, ends_at=later + timedelta(hours=1)
    )
    _ = await desk.sync.cancel_occurrence(OWNER, event.id, later + timedelta(days=4))

    text = desk.servers.text(f"{WORK}a.ics")
    assert "EXDATE:20260603T100000Z" in text and "EXDATE:20260605T100000Z" in text
    stored = await desk.event()
    assert stored.exdates == stored.remote_exdates
    assert len(stored.exdates) == 2


@pytest.mark.parametrize(
    ("until", "written"),
    # A date-only one isn't what RFC 5545 wants here, but it is the form this document has.
    [("20260605T090000Z", "20260605T150000Z"), ("20260606", "20260606")],
)
async def test_a_series_moved_later_in_the_day_keeps_its_last_date(until: str, written: str):
    desk = await _desk(_event(rule=f"RRULE:FREQ=DAILY;UNTIL={until}\r\n"))
    event = await desk.event()
    later = NINE + timedelta(hours=6)
    _ = await desk.sync.update_event(
        OWNER, event.id, starts_at=later, ends_at=later + timedelta(hours=1)
    )
    assert f"UNTIL={written}\r\n" in desk.servers.text(f"{WORK}a.ics")
    await desk.sync_all()
    found = await desk.service.occurrences(OWNER, NINE, NINE + timedelta(days=30))
    assert [o.starts_at.day for o in found] == [1, 2, 3, 4, 5]


async def test_an_edit_that_changes_nothing_asks_nobody():
    desk = await _desk(_event())
    event = await desk.event()
    assert await desk.sync.update_event(OWNER, event.id, title="Standup") == event
    assert desk.servers.seen == []


async def test_an_event_changed_on_the_server_is_not_overwritten():
    desk = await _desk(_event())
    event = await desk.event()
    theirs = _event(title="Theirs")
    desk.servers.put(f"{WORK}a.ics", theirs)

    with pytest.raises(DavRefused, match="sync, then try again"):
        _ = await desk.sync.update_event(OWNER, event.id, title="Mine")

    assert desk.servers.text(f"{WORK}a.ics") == theirs
    assert await desk.event() == event


async def test_a_change_between_the_reading_and_the_writing_is_not_overwritten():
    desk = await _desk(_event())
    event = await desk.event()

    def meanwhile(request: httpx2.Request) -> None:
        if request.method == "PUT":
            desk.servers.put(f"{WORK}a.ics", _event(title="Theirs"))

    desk.servers.rule = meanwhile
    with pytest.raises(DavRefused, match="sync, then try again"):
        _ = await desk.sync.update_event(OWNER, event.id, title="Mine")
    assert "SUMMARY:Theirs" in desk.servers.text(f"{WORK}a.ics")
    assert await desk.event() == event


async def test_a_change_the_document_cannot_take_changes_nothing():
    desk = await _desk(_event("RDATE:20260601T200000Z\r\n"))
    event = await desk.event()
    with pytest.raises(DavRefused, match="extra dates"):
        _ = await desk.sync.update_event(OWNER, event.id, starts_at=NINE + timedelta(minutes=5))
    assert "PUT" not in {method for method, _ in desk.servers.seen}
    assert await desk.event() == event


type Act = Callable[[Desk, str], Coroutine[object, object, object]]


async def _rename(desk: Desk, event_id: str) -> object:
    return await desk.sync.update_event(OWNER, event_id, title="Daily")


async def _cancel(desk: Desk, event_id: str) -> object:
    return await desk.sync.cancel_occurrence(OWNER, event_id, NINE + timedelta(days=2))


async def _delete(desk: Desk, event_id: str) -> object:
    return await desk.sync.delete_event(OWNER, event_id)


ACTS = pytest.mark.parametrize(("act", "method"), [(_rename, "PUT"), (_cancel, "PUT"),
                                                   (_delete, "DELETE")])  # fmt: skip


@ACTS
async def test_a_change_whose_answer_was_lost_is_read_back(act: Act, method: str):
    told, silent = await _desk(_event()), await _desk(_event())
    silent.servers.lose(method, stay_down=False)
    for desk in (told, silent):
        _ = await act(desk, (await desk.event()).id)
        result = await desk.sync.sync(OWNER, desk.work.id)
        assert (result.pulled_created, result.pulled_updated, result.pushed) == (0, 0, 0)

    def said(desk: Desk) -> list[str]:
        return [text.partition("DTSTAMP")[0] for text, _ in desk.servers.objects.values()]

    assert said(told) == said(silent)
    shown = [
        [(e.title, e.exdates) for e in await desk.service.list_events(OWNER)]
        for desk in (told, silent)
    ]
    assert shown[0] == shown[1]


@ACTS
@pytest.mark.parametrize("sync_first", [True, False])
async def test_a_change_that_cannot_be_read_back_is_unknown_and_heals(
    act: Act, method: str, sync_first: bool
):
    desk = await _desk(_event())
    event = await desk.event()
    desk.servers.lose(method, stay_down=True)
    with pytest.raises(OutcomeUnknown, match="isn't known .* sync to find out"):
        _ = await act(desk, event.id)
    assert await desk.event() == event

    desk.servers.restore()
    if sync_first:
        await desk.sync_all()
    if await desk.service.list_events(OWNER):
        _ = await act(desk, event.id)
    await desk.sync_all()
    if act is _delete:
        assert await desk.where() == [] and desk.servers.objects == {}
        return
    assert list(desk.servers.objects) == [f"{WORK}a.ics"]
    stored = await desk.event()
    assert (stored.title == "Daily") is (act is _rename)
    assert len(stored.exdates) == (1 if act is _cancel else 0)


@ACTS
async def test_a_change_the_server_never_got_is_not_made_here(act: Act, method: str):
    desk = await _desk(_event())
    event = await desk.event()
    desk.servers.rule = lambda r: httpx2.Response(503) if r.method == method else None
    with pytest.raises(DavError, match="HTTP 503"):
        _ = await act(desk, event.id)
    assert await desk.event() == event
    assert desk.servers.text(f"{WORK}a.ics") == _event()


async def test_a_server_that_tells_no_etag_keeps_older_local_edits():
    desk = await _desk(_event())
    event = await desk.event()
    _ = await desk.service.update_event(OWNER, event.id, location="Only here")
    desk.servers.silent = True
    _ = await _cancel(desk, event.id)
    await desk.sync_all()
    assert (await desk.event()).location == "Only here"


# --- one occurrence changed --------------------------------------------------


async def _later(desk: Desk, event_id: str) -> EventView:
    day = NINE + timedelta(days=7)
    return await desk.sync.change_occurrence(
        OWNER, event_id, day, starts_at=day + timedelta(hours=6)
    )


async def _shown(desk: Desk) -> list[int]:
    """The hours at which something is on June 8."""
    day = datetime(2026, 6, 8, tzinfo=UTC)
    found = await desk.service.occurrences(OWNER, day, day + timedelta(hours=23))
    return [occurrence.starts_at.hour for occurrence in found]


async def test_a_changed_occurrence_survives_a_lost_answer():
    desk = await _desk(_event())
    desk.servers.lose("PUT", stay_down=False)
    _ = await _later(desk, (await desk.event()).id)
    desk.servers.restore()
    await desk.sync_all()
    assert await _shown(desk) == [15]


async def test_a_changed_occurrence_is_kept_when_the_outcome_is_unknown():
    desk = await _desk(_event())
    desk.servers.lose("PUT", stay_down=True)
    with pytest.raises(OutcomeUnknown, match="the changed event was added"):
        _ = await _later(desk, (await desk.event()).id)
    desk.servers.restore()
    await desk.sync_all()
    assert await _shown(desk) == [15]


async def test_a_refused_change_of_an_occurrence_leaves_only_the_original():
    desk = await _desk(_event())
    desk.servers.rule = lambda r: httpx2.Response(403) if r.method == "PUT" else None
    with pytest.raises(DavRefused):
        _ = await _later(desk, (await desk.event()).id)
    desk.servers.restore()
    await desk.sync_all()
    assert await _shown(desk) == [9]


async def test_a_change_goes_on_after_its_caller_is_stopped():
    desk = await _desk(_event())
    gate = desk.servers.held["PUT"] = Gate()
    task = asyncio.create_task(_later(desk, (await desk.event()).id))
    _ = await gate.reached.wait()
    _ = task.cancel()
    with pytest.raises(asyncio.CancelledError):
        _ = await task
    gate.opened.set()
    # The sync waits for the abandoned change, which holds the calendar.
    await desk.sync_all()
    assert await _shown(desk) == [15]
    assert len(desk.servers.objects) == 2


# --- at the same time --------------------------------------------------------


@pytest.mark.parametrize("gated", ["REPORT", "PUT"])
async def test_a_deletion_during_a_sync_holds(gated: str):
    desk = await _desk(_event())
    own = await desk.service.create_event(OWNER, desk.work.id, title="Own", starts_at=NINE)
    gate = desk.servers.held[gated] = Gate()
    syncing = asyncio.create_task(desk.sync_all())
    _ = await gate.reached.wait()
    deleting = asyncio.create_task(desk.sync.delete_event(OWNER, own.id))
    standup = await _named(desk, "Standup")
    cancelling = asyncio.create_task(_cancel(desk, standup))
    await asyncio.sleep(0.01)
    assert not deleting.done() and not cancelling.done()
    gate.opened.set()
    _ = await asyncio.gather(syncing, deleting, cancelling)

    await desk.sync_all()
    assert list(desk.servers.objects) == [f"{WORK}a.ics"]
    [event] = await desk.service.list_events(OWNER)
    assert event.id == standup and len(event.exdates) == 1


async def _named(desk: Desk, title: str) -> str:
    return next(e.id for e in await desk.service.list_events(OWNER) if e.title == title)


async def test_a_change_gives_up_on_a_long_sync_with_a_reason(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("services.calendar.exclusive.WAIT_S", 0.02)
    desk = await _desk(_event())
    event = await desk.event()
    gate = desk.servers.held["REPORT"] = Gate()
    syncing = asyncio.create_task(desk.sync_all())
    _ = await gate.reached.wait()
    with pytest.raises(CalendarBusy, match="busy with a sync or another change; try again"):
        await desk.sync.delete_event(OWNER, event.id)
    gate.opened.set()
    await syncing
    await desk.sync.delete_event(OWNER, event.id)
    assert desk.servers.objects == {}


async def test_opposite_moves_do_not_block_each_other():
    desk = await _desk(_event())
    home = await desk.calendar("Home", HOME)
    desk.servers.put(f"{HOME}b.ics", _event(title="Dinner").replace("a@remote", "b@remote"))
    await desk.sync_all()
    standup, dinner = await _named(desk, "Standup"), await _named(desk, "Dinner")
    _ = await asyncio.gather(
        desk.sync.update_event(OWNER, standup, calendar_id=home),
        desk.sync.update_event(OWNER, dinner, calendar_id=desk.work.id),
    )
    await desk.sync_all()
    assert await desk.where() == ["Home", "Work"]
    assert len(desk.servers.objects) == 2


# --- what isn't the operator's alone ----------------------------------------


async def test_one_of_several_dates_of_an_invitation_is_not_deleted():
    dates = _event(rule="RECURRENCE-ID:20260601T090000Z\r\n", extra=INVITED)
    second = dates[dates.index("BEGIN:VEVENT") : dates.index("END:VCALENDAR")]
    second = second.replace("20260601", "20260608")
    desk = await _desk(dates.replace("END:VCALENDAR", f"{second}END:VCALENDAR"))
    with pytest.raises(DavRefused, match="decline them all"):
        await desk.sync.delete_event(OWNER, (await desk.event()).id)
    assert len(desk.servers.objects) == 1

    alone = await _desk(dates)
    await alone.sync.delete_event(OWNER, (await alone.event()).id)
    assert alone.servers.objects == {}


@pytest.mark.parametrize("read_only", [True, False])
async def test_events_of_an_earlier_server_are_not_uploaded_to_the_next(read_only: bool):
    desk = await _desk(_event(), read_only=read_only)
    own = await desk.service.create_event(OWNER, desk.work.id, title="Own", starts_at=NINE)
    _ = await desk.service.update_calendar(OWNER, desk.work.id, caldav_url=ELSEWHERE)
    for _ in range(2):
        await desk.sync_all()
    titles = sorted(e.title for e in await desk.service.list_events(OWNER))
    uploaded = [url for url in desk.servers.objects if url.startswith(ELSEWHERE)]
    if read_only:
        assert titles == ["Own"] and uploaded == []
    else:
        assert titles == ["Own", "Standup"]
        assert uploaded == [f"{ELSEWHERE}{own.uid}.ics"]

    # Back on the old server, its event is recognized.
    _ = await desk.service.update_calendar(OWNER, desk.work.id, caldav_url=WORK)
    await desk.sync_all()
    assert (await desk.service.get_event(OWNER, await _named(desk, "Standup"))).remote_href


async def test_an_event_that_cannot_be_read_is_kept():
    desk = await _desk(_event())
    desk.servers.put(f"{WORK}a.ics", _event().replace("DTSTART:20260601T090000Z", "DTSTART:soon"))
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.removed_locally, result.skipped) == (0, 1)
    assert await desk.where() == ["Work"]


async def test_an_invitation_is_not_changed():
    desk = await _desk(_event(INVITED))
    event = await desk.event()
    with pytest.raises(DavRefused, match="only the event's organizer"):
        _ = await desk.sync.update_event(OWNER, event.id, starts_at=NINE + timedelta(hours=1))
    assert await desk.event() == event


async def test_a_change_the_server_quietly_undoes_is_reported():
    """The operator is a guest by an address the server knows and Hephaestus doesn't."""
    desk = await _desk(_event(INVITED.replace(ME, "alias@x.example")))
    event = await desk.event()

    def revert(request: httpx2.Request) -> httpx2.Response | None:
        return httpx2.Response(204) if request.method == "PUT" else None

    desk.servers.rule = revert
    with pytest.raises(DavRefused, match="did not keep the change"):
        _ = await desk.sync.update_event(OWNER, event.id, title="Mine")
    assert await desk.event() == event

    desk.servers.rule = lambda r: httpx2.Response(403) if r.method == "PUT" else None
    with pytest.raises(DavRefused, match="someone else organizes"):
        _ = await desk.sync.update_event(OWNER, event.id, title="Mine")


async def test_a_read_only_calendars_event_is_not_changed_or_moved():
    desk = await _desk(_event(), read_only=True)
    event = await desk.event()
    local = await desk.calendar("Local", None)
    closed = await desk.calendar("Closed", None, read_only=True)
    with pytest.raises(ValueError, match="read-only"):
        _ = await desk.sync.update_event(OWNER, event.id, title="Mine")
    with pytest.raises(ValueError, match="read-only"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=local)

    own = await desk.service.create_event(OWNER, local, title="Own", starts_at=NINE)
    with pytest.raises(ValueError, match="read-only"):
        _ = await desk.sync.update_event(OWNER, own.id, calendar_id=closed)
    assert desk.servers.seen == []


async def test_a_difference_made_here_before_is_not_sent_with_another_edit():
    desk = await _desk(_event())
    event = await desk.event()
    _ = await desk.service.update_event(OWNER, event.id, location="Only here")
    _ = await desk.sync.update_event(OWNER, event.id, title="Daily")
    assert "Only here" not in desk.servers.text(f"{WORK}a.ics")
    assert (await desk.event()).location == "Only here"


# --- moves ------------------------------------------------------------------


async def test_one_accounts_server_moves_the_event_itself():
    desk = await _desk(_event(GUESTS + ALARM))
    event = await desk.event()
    home = await desk.calendar("Home", HOME)
    moved = await desk.sync.update_event(OWNER, event.id, calendar_id=home, title="Daily")

    assert moved.calendar_id == home and moved.title == "Daily"
    [(url, (text, _))] = desk.servers.objects.items()
    assert url.startswith(HOME) and GUESTS + ALARM in text
    assert "DELETE" not in {method for method, _ in desk.servers.seen}
    await desk.sync_all()
    assert await desk.where() == ["Home"]
    assert len(desk.servers.objects) == 1


@pytest.mark.parametrize("sync_first", [True, False])
async def test_a_servers_own_move_whose_answer_was_lost_heals(sync_first: bool):
    desk = await _desk(_event(GUESTS))
    event = await desk.event()
    home = await desk.calendar("Home", HOME)
    desk.servers.lose("MOVE", stay_down=True)
    with pytest.raises(OutcomeUnknown):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=home)
    desk.servers.restore()
    if not sync_first:
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=home)
    await desk.sync_all()
    assert await desk.where() == ["Home"] and len(desk.servers.objects) == 1


@pytest.mark.parametrize("method", ["MOVE", "PUT", "DELETE"])
async def test_a_move_whose_answer_was_lost_is_read_back(method: str):
    desk = await _desk(_event())
    event = await desk.event()
    other = await desk.calendar("Other", HOME if method == "MOVE" else ELSEWHERE)
    desk.servers.lose(method, stay_down=False)
    moved = await desk.sync.update_event(OWNER, event.id, calendar_id=other)
    assert moved.calendar_id == other
    desk.servers.restore()
    await desk.sync_all()
    assert await desk.where() == ["Other"] and len(desk.servers.objects) == 1


async def test_a_move_to_another_server_takes_the_whole_document():
    desk = await _desk(_event())
    event = await desk.event()
    away = await desk.calendar("Away", ELSEWHERE)
    _ = await desk.sync.update_event(OWNER, event.id, calendar_id=away)
    [(url, (text, _))] = desk.servers.objects.items()
    assert url.startswith(ELSEWHERE) and text == _event()
    await desk.sync_all()
    assert await desk.where() == ["Away"]


@pytest.mark.parametrize("target", [ELSEWHERE, None])
async def test_an_event_with_guests_does_not_leave_its_server(target: str | None):
    desk = await _desk(_event(GUESTS))
    event = await desk.event()
    other = await desk.calendar("Other", target)
    with pytest.raises(DavRefused, match="other people"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=other)
    assert list(desk.servers.objects) == [f"{WORK}a.ics"]
    assert await desk.event() == event


async def test_a_move_whose_original_stays_is_undone():
    desk = await _desk(_event())
    event = await desk.event()
    away = await desk.calendar("Away", ELSEWHERE)
    desk.servers.rule = lambda r: (
        httpx2.Response(403) if r.method == "DELETE" and str(r.url).startswith(WORK) else None
    )
    with pytest.raises(DavRefused, match="HTTP 403"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=away)
    assert list(desk.servers.objects) == [f"{WORK}a.ics"]
    assert await desk.event() == event


async def test_a_failed_move_says_what_was_saved():
    desk = await _desk(_event())
    event = await desk.event()
    away = await desk.calendar("Away", ELSEWHERE)
    desk.servers.rule = lambda r: httpx2.Response(507) if str(r.url).startswith(ELSEWHERE) else None
    with pytest.raises(DavError, match="other changes were saved, but the move wasn't finished"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=away, title="Daily")
    assert (await desk.event()).title == "Daily"
    assert await desk.where() == ["Work"]


@pytest.mark.parametrize("losing", ["PUT", "DELETE"])
@pytest.mark.parametrize("deleted", [True, False])
@pytest.mark.parametrize("sync_first", [True, False])
async def test_a_move_between_servers_whose_answer_was_lost_heals(
    losing: str, deleted: bool, sync_first: bool
):
    desk = await _desk(_event())
    event = await desk.event()
    away = await desk.calendar("Away", ELSEWHERE)
    desk.servers.lose(losing, stay_down=True)
    if not deleted:
        desk.servers.rule = lambda r: httpx2.Response(500) if r.method == "DELETE" else None
    with pytest.raises(DavError, match="may now be in both calendars"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=away)
    assert desk.servers.objects, "one copy is always left"

    desk.servers.restore()
    if sync_first:
        await desk.sync_all()
    held = [e for e in await desk.service.list_events(OWNER) if e.calendar_id != away]
    for each in held:
        _ = await desk.sync.update_event(OWNER, each.id, calendar_id=away)
    await desk.sync_all()
    assert await desk.where() == ["Away"]
    assert [url.startswith(ELSEWHERE) for url in desk.servers.objects] == [True]


async def test_a_move_off_the_server_deletes_its_copy():
    desk = await _desk(_event())
    event = await desk.event()
    local = await desk.calendar("Local", None)
    moved = await desk.sync.update_event(OWNER, event.id, calendar_id=local)
    assert (moved.remote_href, moved.remote_etag, moved.remote_exdates) == (None, None, None)
    assert desk.servers.objects == {}
    await desk.sync_all()
    assert await desk.where() == ["Local"]


@pytest.mark.parametrize("deleted", [True, False])
async def test_a_move_off_the_server_whose_answer_was_lost_loses_nothing(deleted: bool):
    desk = await _desk(_event())
    event = await desk.event()
    local = await desk.calendar("Local", None)
    desk.servers.lose("DELETE", stay_down=True)
    if not deleted:
        desk.servers.rule = lambda r: httpx2.Response(500) if r.method == "DELETE" else None
    with pytest.raises(DavError, match="sync, then move the event again"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=local)

    desk.servers.restore()
    await desk.sync_all()
    assert await desk.where() == ["Work"] and len(desk.servers.objects) == 1
    _ = await desk.sync.update_event(OWNER, (await desk.event()).id, calendar_id=local)
    assert await desk.where() == ["Local"] and desk.servers.objects == {}


async def test_a_local_event_moved_to_a_synced_calendar_is_uploaded_by_the_next_sync():
    desk = await _desk(_event())
    local = await desk.calendar("Local", None)
    own = await desk.service.create_event(OWNER, local, title="Own", starts_at=NINE)
    _ = await desk.sync.update_event(OWNER, own.id, calendar_id=desk.work.id)
    assert desk.servers.seen == []
    await desk.sync_all()
    assert await desk.where() == ["Work", "Work"]
    assert len(desk.servers.objects) == 2


async def test_an_event_does_not_join_a_calendar_that_has_it():
    desk = await _desk(_event())
    event = await desk.event()
    local = await desk.calendar("Local", None)
    _ = await desk.service.create_event(OWNER, local, title="Copy", starts_at=NINE, uid=event.uid)
    with pytest.raises(ValueError, match="already has this event"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=local)
    assert len(desk.servers.objects) == 1
