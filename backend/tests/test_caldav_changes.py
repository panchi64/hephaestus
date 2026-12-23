"""The operator's edits and moves, against in-memory CalDAV servers reached through the real
client: what each place holds after a success, a refusal, and an answer that never came."""

from __future__ import annotations

import asyncio
import random
import tempfile
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, text
from sqlmodel import Session, select

from core.db import init_db, make_engine
from core.exceptions import SSRFError
from core.vault import Vault, VaultLocked
from models.calendar import CalendarEvent, CalendarOverride
from routes.deps import app_state
from services.calendar import CalendarService, CalendarView, EventView, OccurrenceView
from services.calendar.caldav import CalDavSync
from services.calendar.dav import DavCollection, DavError, DavRefused, OutcomeUnknown
from services.calendar.exclusive import CalendarBusy
from services.calendar.ics_files import export_calendar, import_into
from services.calendar.overrides import ChangedDatesLost
from services.calendar.views import DateEdit, Override

from ._calendar_oracle import Shown, shown_in
from ._helpers import client_app
from ._schema import init_db_at

OWNER = "operator"
ME = "me@x.example"
WORK = "https://dav.example.com/me/work/"
HOME = "https://dav.example.com/me/home/"
ELSEWHERE = "https://other.example.net/me/cal/"
GUESTS = f"ORGANIZER:mailto:{ME}\r\nATTENDEE:mailto:ana@x.example\r\n"
INVITED = f"ORGANIZER:mailto:boss@x.example\r\nATTENDEE:mailto:{ME}\r\n"
ALARM = "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT5M\r\nEND:VALARM\r\n"
NINE = datetime(2026, 6, 1, 9, tzinfo=UTC)

PARIS = ZoneInfo("Europe/Paris")
#: A series as Outlook writes one, with its own definition of a zone it names Windows' way.
OUTLOOK = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VTIMEZONE
TZID:Romance Standard Time
BEGIN:STANDARD
DTSTART:16010101T030000
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
RRULE:FREQ=YEARLY;INTERVAL=1;BYDAY=-1SU;BYMONTH=10
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:16010101T020000
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
RRULE:FREQ=YEARLY;INTERVAL=1;BYDAY=-1SU;BYMONTH=3
END:DAYLIGHT
END:VTIMEZONE
BEGIN:VEVENT
UID:a@remote
SUMMARY:Standup
DTSTART;TZID=Romance Standard Time:20260907T090000
DTEND;TZID=Romance Standard Time:20260907T093000
RRULE:FREQ=WEEKLY;BYDAY=MO
END:VEVENT
END:VCALENDAR
""".replace("\n", "\r\n")

type Rule = Callable[[httpx2.Request], httpx2.Response | None]


def _event(extra: str = ALARM, title: str = "Standup", rule: str = "RRULE:FREQ=DAILY\r\n") -> str:
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:a@remote\r\n"
        + f"SUMMARY:{title}\r\nDTSTART:20260601T090000Z\r\nDURATION:PT1H\r\n{rule}{extra}"
        + "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )


class Gate:
    """Holds one request at the server until it is opened, before or after it is carried out."""

    def __init__(self, *, carried_out: bool = False) -> None:
        self.carried_out: bool = carried_out
        self.reached: asyncio.Event = asyncio.Event()
        self.opened: asyncio.Event = asyncio.Event()

    async def hold(self) -> None:
        self.reached.set()
        _ = await self.opened.wait()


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
    #: Methods whose request gets no answer and is carried out only at `catch_up`.
    delaying: set[str] = field(default_factory=set)
    late: list[httpx2.Request] = field(default_factory=list)
    #: What the next request of a method waits for, once it has been noticed.
    held: dict[str, Gate] = field(default_factory=dict)
    #: Whether a write is answered without the new etag.
    silent: bool = False
    #: Where the signed-in user's account is, and the addresses it lists.
    principal: str | None = "/principals/me/"
    addresses: list[str] = field(default_factory=list)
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

    def catch_up(self) -> None:
        self.delaying = set()
        for request in self.late:
            _ = self.answer(request)

    def fail(self, method: str, status: int, at: str = "", *, carried_out: bool = False) -> None:
        """Answer a method's requests at an address with a status, until `restore`."""

        def rule(request: httpx2.Request) -> httpx2.Response | None:
            if request.method != method or not str(request.url).startswith(at):
                return None
            if carried_out:
                _ = self.answer(request)
            return httpx2.Response(status)

        self.add_rule(rule)

    def repeat(self, method: str) -> None:
        """Carry out a method's requests twice and give the second answer, as a proxy may."""

        def rule(request: httpx2.Request) -> httpx2.Response | None:
            if request.method != method:
                return None
            _ = self.answer(request)
            return self.answer(request)

        self.add_rule(rule)

    def add_rule(self, rule: Rule) -> None:
        earlier = self.rule
        self.rule = lambda request: (earlier(request) if earlier else None) or rule(request)

    async def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.seen.append((request.method, str(request.url)))
        if self.down:
            raise httpx2.ConnectError("unreachable", request=request)
        gate = self.held.pop(request.method, None)
        if gate is not None and not gate.carried_out:
            await gate.hold()
        if request.method in self.delaying:
            self.late.append(request)
            raise httpx2.ReadTimeout("timed out", request=request)
        response = (self.rule(request) if self.rule else None) or self.answer(request)
        if gate is not None and gate.carried_out:
            await gate.hold()
        if request.method in self.losing:
            self.down = self.stay_down
            raise httpx2.ReadTimeout("timed out", request=request)
        return response

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if request.method == "REPORT":
            return httpx2.Response(207, content=self._listing(url))
        if request.method == "PROPFIND":
            return httpx2.Response(207, content=self._account(request.content.decode()))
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

    def _account(self, query: str) -> bytes:
        if "current-user-principal" in query:
            name, hrefs = "d:current-user-principal", [self.principal] if self.principal else []
        else:
            name, hrefs = "c:calendar-user-address-set", self.addresses
        held = "".join(f"<d:href>{href}</d:href>" for href in hrefs)
        return (
            '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response>'
            + f"<d:href>/</d:href><d:propstat><d:prop><{name}>{held}</{name}></d:prop>"
            + "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>"
        ).encode()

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
    return await _desk_on(CalendarService(engine, vault), document, read_only=read_only)


def _syncer(service: CalendarService, servers: Servers) -> CalDavSync:
    def connect(url: str, username: str | None, password: str | None) -> DavCollection:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(servers.handle))
        return DavCollection(url, username, password, client=client)

    return CalDavSync(service, connector=connect)


async def _desk_on(service: CalendarService, document: str, *, read_only: bool = False) -> Desk:
    servers = Servers()
    servers.put(f"{WORK}a.ics", document)
    work = await service.create_calendar(
        OWNER,
        "Work",
        caldav_url=WORK,
        caldav_username=ME,
        caldav_password="pw",
        read_only=read_only,
    )
    desk = Desk(service, servers, _syncer(service, servers), work)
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
    [("20260605T090000Z", "20260605T150000Z"), ("20260605", "20260605")],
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


@ACTS
@pytest.mark.parametrize("status", [None, 504])
async def test_a_change_the_server_may_still_make_is_unknown(
    act: Act, method: str, status: int | None
):
    desk = await _desk(_event())
    event = await desk.event()
    if status is None:
        desk.servers.delaying = {method}
    else:
        desk.servers.fail(method, status)
    with pytest.raises(OutcomeUnknown, match="sync to find out"):
        _ = await act(desk, event.id)
    assert await desk.event() == event


@ACTS
async def test_a_change_a_proxy_sent_twice_was_made(act: Act, method: str):
    desk = await _desk(_event())
    desk.servers.repeat(method)
    _ = await act(desk, (await desk.event()).id)
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.pulled_created, result.pulled_updated) == (0, 0)
    assert (desk.servers.objects == {}) is (act is _delete)


async def test_a_server_that_tells_no_etag_keeps_older_local_edits():
    desk = await _desk(_event())
    event = await desk.event()
    _ = await desk.service.update_event(OWNER, event.id, location="Only here")
    desk.servers.silent = True
    _ = await _cancel(desk, event.id)
    await desk.sync_all()
    assert (await desk.event()).location == "Only here"


# --- one occurrence changed --------------------------------------------------


#: The date the changes below are made to, by its original start.
EIGHTH = NINE + timedelta(days=7)


async def _later(desk: Desk, event_id: str) -> OccurrenceView:
    return await desk.sync.change_occurrence(
        OWNER, event_id, EIGHTH, starts_at=EIGHTH + timedelta(hours=6)
    )


async def _shown(desk: Desk) -> list[int]:
    """The hours at which something is on June 8."""
    day = datetime(2026, 6, 8, tzinfo=UTC)
    found = await desk.service.occurrences(OWNER, day, day + timedelta(hours=23))
    return [occurrence.starts_at.hour for occurrence in found]


async def _unchanged_by_sync(desk: Desk) -> None:
    before, texts = await desk.event(), dict(desk.servers.objects)
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.pulled_created, result.pulled_updated, result.pushed) == (0, 0, 0)
    assert await desk.event() == before and desk.servers.objects == texts


async def test_a_changed_date_stays_in_its_series_with_its_guests():
    original = _event(GUESTS + ALARM + "X-ROOM:4\r\n")
    desk = await _desk(original)
    event = await desk.event()
    changed = await _later(desk, event.id)
    assert (changed.event_id, changed.original_start, changed.changed) == (event.id, EIGHTH, True)
    assert changed.starts_at == EIGHTH + timedelta(hours=6)

    [(text, _)] = desk.servers.objects.values()
    series, date = text.split("BEGIN:VEVENT\r\n")[1:]
    assert original.split("BEGIN:VEVENT\r\n")[1].removesuffix("END:VCALENDAR\r\n") == series
    assert GUESTS + ALARM in date
    for line in ("RECURRENCE-ID:20260608T090000Z", "DTSTART:20260608T150000Z", "DURATION:PT1H",
                 "SEQUENCE:1", "X-ROOM:4", "UID:a@remote"):  # fmt: skip
        assert f"{line}\r\n" in date
    assert "RRULE" not in date and "DTSTAMP" in date
    assert await _shown(desk) == [15]
    await _unchanged_by_sync(desk)


async def test_a_date_changed_again_edits_its_override_and_can_then_be_deleted():
    desk = await _desk(_event(GUESTS))
    event_id = (await desk.event()).id
    _ = await _later(desk, event_id)
    again = await desk.sync.change_occurrence(OWNER, event_id, EIGHTH, title="Review")
    assert (again.title, again.starts_at.hour) == ("Review", 15)
    text = desk.servers.text(f"{WORK}a.ics")
    assert text.count("RECURRENCE-ID") == 1 and text.count("SEQUENCE:1\r\n") == 1
    assert "SUMMARY:Review" in text and "SUMMARY:Standup" in text
    await _unchanged_by_sync(desk)

    # By where it shows now, as the calendar page and Talos name it.
    shown = EIGHTH + timedelta(hours=6)
    stored = await desk.sync.cancel_occurrence(OWNER, event_id, shown, shown=True)
    assert (stored.exdates, stored.overrides) == ([EIGHTH.isoformat()], ())
    text = desk.servers.text(f"{WORK}a.ics")
    assert "RECURRENCE-ID" not in text and "EXDATE:20260608T090000Z" in text
    assert await _shown(desk) == []
    await _unchanged_by_sync(desk)
    with pytest.raises(ValueError, match="was deleted from the series"):
        _ = await _later(desk, event_id)


async def test_a_date_can_get_another_zone_and_be_all_day():
    desk = await _desk(_event())
    event_id = (await desk.event()).id
    zoned = await desk.sync.change_occurrence(
        OWNER, event_id, EIGHTH, starts_at=EIGHTH, timezone="Europe/Paris"
    )
    assert (zoned.starts_at, zoned.timezone) == (EIGHTH, "Europe/Paris")
    text = desk.servers.text(f"{WORK}a.ics")
    assert "DTSTART;TZID=Europe/Paris:20260608T110000" in text
    assert text.count("BEGIN:VTIMEZONE") == 1
    await _unchanged_by_sync(desk)

    whole = await desk.sync.change_occurrence(OWNER, event_id, EIGHTH, all_day=True)
    day = datetime(2026, 6, 8, tzinfo=UTC)
    assert (whole.all_day, whole.starts_at, whole.ends_at) == (True, day, day + timedelta(days=1))
    text = desk.servers.text(f"{WORK}a.ics")
    assert "RECURRENCE-ID:20260608T090000Z" in text and "DTSTART;VALUE=DATE:20260608" in text
    await _unchanged_by_sync(desk)
    with pytest.raises(ValueError, match="needs a start time"):
        _ = await desk.sync.change_occurrence(OWNER, event_id, EIGHTH, all_day=False)


async def test_a_date_moved_to_the_second_pass_of_an_hour_stays_there():
    """In Paris, 02:30 comes twice on October 25, and a document can only name the first."""
    desk = await _desk(OUTLOOK)
    event_id = (await desk.event()).id
    date = datetime(2026, 10, 26, 9, tzinfo=PARIS)
    second = datetime(2026, 10, 25, 1, 30, tzinfo=UTC)
    moved = await desk.sync.change_occurrence(OWNER, event_id, date, starts_at=second)
    assert moved.starts_at == second
    assert "DTSTART:20261025T013000Z" in desk.servers.text(f"{WORK}a.ics")
    await _unchanged_by_sync(desk)


async def test_editing_the_series_carries_its_changed_dates_in_both_places():
    desk = await _desk(_event(GUESTS))
    event_id = (await desk.event()).id
    _ = await _later(desk, event_id)
    ninth = EIGHTH + timedelta(days=1)
    _ = await desk.sync.change_occurrence(OWNER, event_id, ninth, title="Review")
    ten = NINE + timedelta(hours=1)
    edited = await desk.sync.update_event(
        OWNER, event_id, title="Daily", starts_at=ten, ends_at=ten + timedelta(hours=2)
    )
    hour, longer = timedelta(hours=1), timedelta(hours=2)
    assert [(o.original_start, o.title, o.starts_at, o.ends_at) for o in edited.overrides] == [
        (EIGHTH + hour, "Daily", EIGHTH + 6 * hour, EIGHTH + 7 * hour),
        (ninth + hour, "Review", ninth + hour, ninth + hour + longer),
    ]
    await _unchanged_by_sync(desk)


async def test_a_schedule_without_a_place_for_a_changed_date_is_refused_until_told():
    desk = await _desk(_event())
    event = await desk.event()
    _ = await _later(desk, event.id)
    before, texts = await desk.event(), dict(desk.servers.objects)
    for name in ("Work", "Local"):
        if name == "Local":
            local = await desk.calendar("Local", None)
            before = await desk.sync.update_event(OWNER, event.id, calendar_id=local)
            texts = {}
        with pytest.raises(ChangedDatesLost, match="Jun 8, 2026"):
            _ = await desk.sync.update_event(OWNER, event.id, clear_rrule=True)
        assert await desk.event() == before and desk.servers.objects == texts
    single = await desk.sync.update_event(
        OWNER, event.id, clear_rrule=True, drop_changed_dates=[EIGHTH]
    )
    assert (single.rrule, single.overrides) == (None, ())


async def test_a_changed_date_only_the_server_knows_is_not_lost_unsaid():
    """As in the time between an upgrade and the first sync."""
    desk = await _desk(_with_dates(MOVED))
    event = await desk.event()
    _before_changed_dates(desk, event)
    before, text = await desk.event(), desk.servers.text(f"{WORK}a.ics")
    with pytest.raises(ChangedDatesLost) as refused:
        _ = await desk.sync.update_event(OWNER, event.id, clear_rrule=True)
    assert [(d.original_start, d.starts_at.hour) for d in refused.value.dates] == [(EIGHTH, 15)]
    assert await desk.event() == before and desk.servers.text(f"{WORK}a.ics") == text
    _ = await desk.sync.update_event(OWNER, event.id, clear_rrule=True, drop_changed_dates=[EIGHTH])
    assert "RECURRENCE-ID" not in desk.servers.text(f"{WORK}a.ics")


async def test_a_single_date_from_a_file_is_edited_and_deleted_on_the_server():
    desk = await _desk(_event())
    _ = await desk.sync.delete_event(OWNER, (await desk.event()).id)
    _ = await import_into(desk.service, OWNER, desk.work.id, _only_dates(MOVED))
    await desk.sync_all()
    [url] = desk.servers.objects
    assert "RECURRENCE-ID:20260608T090000Z" in desk.servers.text(url)
    event_id = (await desk.event()).id

    sixteen = EIGHTH.replace(hour=16)
    _ = await desk.sync.update_event(OWNER, event_id, title="Talk", starts_at=sixteen)
    text = desk.servers.text(url)
    assert "SUMMARY:Talk" in text and "20260608T160000" in text
    assert text.count("BEGIN:VEVENT") == text.count("RECURRENCE-ID:20260608T090000Z") == 1
    [shown] = await desk.service.occurrences(OWNER, NINE, NINE + timedelta(days=30))
    assert (shown.title, shown.starts_at, shown.recurring) == ("Talk", sixteen, False)
    await _unchanged_by_sync(desk)

    # Named as a date, as Talos may, it is the same event.
    _ = await desk.sync.change_occurrence(OWNER, event_id, sixteen, shown=True, title="Chat")
    assert "SUMMARY:Chat" in desk.servers.text(url)
    await _unchanged_by_sync(desk)

    # With a rule of its own it is a date of no other series.
    repeated = await desk.sync.update_event(OWNER, event_id, rrule="FREQ=DAILY")
    assert (repeated.starts_at, repeated.title) == (sixteen, "Chat")
    text = desk.servers.text(url)
    assert "RRULE:FREQ=DAILY" in text and "RECURRENCE-ID" not in text
    await _unchanged_by_sync(desk)
    await desk.sync.delete_event(OWNER, event_id)
    assert desk.servers.objects == {}


async def test_a_single_date_that_someone_else_organizes_is_not_changed():
    desk = await _desk(_only_dates(MOVED + INVITED))
    event = await desk.event()
    with pytest.raises(DavRefused, match="only the event's organizer"):
        _ = await desk.sync.update_event(OWNER, event.id, title="Mine")
    assert await desk.event() == event
    await desk.sync.delete_event(OWNER, event.id)
    assert desk.servers.objects == {}


async def test_a_date_cancelled_in_another_form_is_read_and_kept_so():
    paris = _event("EXDATE;VALUE=DATE:20260608\r\nEXDATE:20260610T090000\r\n").replace(
        "DTSTART:20260601T090000Z", "DTSTART;TZID=Europe/Paris:20260601T090000"
    )
    desk = await _desk(paris)
    event = await desk.event()
    assert await _shown(desk) == []
    with pytest.raises(ValueError, match="was deleted"):
        _ = await desk.sync.change_occurrence(OWNER, event.id, EIGHTH.replace(hour=7), title="X")
    # Moved with the series, each is written in the series' own form.
    _ = await desk.sync.update_event(OWNER, event.id, starts_at=NINE)
    text = desk.servers.text(f"{WORK}a.ics")
    for day in ("08", "10"):
        assert f"EXDATE;TZID=Europe/Paris:202606{day}T110000\r\n" in text
    await _unchanged_by_sync(desk)


async def test_a_series_with_a_cancellation_that_cannot_be_told_says_so():
    desk = await _desk(_event())
    unclear = _event("EXDATE;VALUE=DATE:20260608\r\n", rule="RRULE:FREQ=DAILY;BYHOUR=9,15\r\n")
    desk.servers.put(f"{WORK}a.ics", unclear)
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.pulled_updated, result.skipped) == (1, 1)
    event = await desk.event()
    for change in (
        desk.sync.change_occurrence(OWNER, event.id, EIGHTH, title="Mine"),
        desk.sync.update_event(OWNER, event.id, starts_at=NINE, timezone="Europe/Paris"),
    ):
        with pytest.raises(DavRefused, match="can't be told which dates are deleted"):
            _ = await change
    assert desk.servers.text(f"{WORK}a.ics") == unclear


async def test_changing_a_date_to_what_it_is_asks_nobody():
    desk = await _desk(_event())
    event_id = (await desk.event()).id
    same = await desk.sync.change_occurrence(OWNER, event_id, EIGHTH, title="Standup")
    assert not same.changed and desk.servers.seen == []
    with pytest.raises(ValueError, match="no date at that time"):
        _ = await desk.sync.change_occurrence(
            OWNER, event_id, EIGHTH + timedelta(hours=1), title="Later"
        )


async def test_a_changed_occurrence_survives_a_lost_answer():
    desk = await _desk(_event())
    desk.servers.lose("PUT", stay_down=False)
    _ = await _later(desk, (await desk.event()).id)
    desk.servers.restore()
    assert await _shown(desk) == [15]
    await desk.sync_all()
    assert await _shown(desk) == [15]


@pytest.mark.parametrize("carried_out", [True, False])
@pytest.mark.parametrize("sync_first", [True, False])
async def test_a_changed_occurrence_whose_outcome_is_unknown_heals(
    carried_out: bool, sync_first: bool
):
    desk = await _desk(_event())
    event = await desk.event()
    desk.servers.lose("PUT", stay_down=True)
    if not carried_out:
        desk.servers.rule = lambda r: httpx2.Response(500) if r.method == "PUT" else None
    with pytest.raises(OutcomeUnknown, match="isn't known whether it made the change; sync"):
        _ = await _later(desk, event.id)
    assert await desk.event() == event

    desk.servers.restore()
    if sync_first:
        await desk.sync_all()
        assert await _shown(desk) == [15 if carried_out else 9]
    _ = await _later(desk, event.id)
    await desk.sync_all()
    assert await _shown(desk) == [15]
    assert desk.servers.text(f"{WORK}a.ics").count("RECURRENCE-ID") == 1


async def test_a_refused_change_of_an_occurrence_leaves_only_the_original():
    desk = await _desk(_event())
    desk.servers.rule = lambda r: httpx2.Response(403) if r.method == "PUT" else None
    with pytest.raises(DavRefused):
        _ = await _later(desk, (await desk.event()).id)
    assert await _shown(desk) == [9]
    desk.servers.restore()
    await desk.sync_all()
    assert await _shown(desk) == [9]


async def test_a_change_of_an_occurrence_made_late_arrives_with_the_next_sync():
    desk = await _desk(_event())
    desk.servers.delaying = {"PUT"}
    with pytest.raises(OutcomeUnknown, match="isn't known"):
        _ = await _later(desk, (await desk.event()).id)
    assert await _shown(desk) == [9]
    desk.servers.catch_up()
    await desk.sync_all()
    assert await _shown(desk) == [15]


async def test_a_changed_occurrence_that_only_the_server_has_arrives_with_the_next_sync(
    monkeypatch: pytest.MonkeyPatch,
):
    desk = await _desk(_event())

    async def locked(*_args: object, **_kwargs: object) -> EventView:
        raise VaultLocked

    with monkeypatch.context() as patched:
        patched.setattr(desk.service, "update_event", locked)
        with pytest.raises(VaultLocked):
            _ = await _later(desk, (await desk.event()).id)
    await desk.sync_all()
    assert await _shown(desk) == [15]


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
    assert len(desk.servers.objects) == 1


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
    desk = await _desk(_event())
    own = await desk.service.create_event(OWNER, desk.work.id, title="Own", starts_at=NINE)
    _ = await desk.service.update_calendar(
        OWNER, desk.work.id, caldav_url=ELSEWHERE, read_only=read_only
    )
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


async def test_an_event_listed_without_its_content_is_kept():
    desk = await _desk(_event())
    broken = (
        '<d:multistatus xmlns:d="DAV:"><d:response>'
        + f"<d:href>{WORK}a.ics</d:href><d:status>HTTP/1.1 503 Busy</d:status></d:response>"
        + "</d:multistatus>"
    )
    desk.servers.add_rule(
        lambda r: httpx2.Response(207, text=broken) if r.method == "REPORT" else None
    )
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.removed_locally, result.skipped) == (0, 1)
    assert await desk.where() == ["Work"]


@pytest.mark.parametrize("failure", ["lost", "failed", "repeated"])
async def test_an_upload_that_went_through_is_linked(failure: str):
    desk = await _desk(_event())
    own = await desk.service.create_event(OWNER, desk.work.id, title="Own", starts_at=NINE)
    if failure == "lost":
        desk.servers.lose("PUT", stay_down=False)
    elif failure == "failed":
        desk.servers.fail("PUT", 502, carried_out=True)
    else:
        desk.servers.repeat("PUT")
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert result.pushed == 1

    desk.servers.restore()
    _ = await desk.sync.update_event(OWNER, own.id, title="Renamed")
    assert "SUMMARY:Renamed" in desk.servers.text(f"{WORK}{own.uid}.ics")
    await desk.sync_all()
    assert (await desk.service.get_event(OWNER, own.id)).title == "Renamed"


async def test_a_series_stored_in_utc_for_want_of_its_zone_gets_it():
    desk = await _desk(OUTLOOK)
    stored = await desk.event()
    _ = await desk.service.update_event(OWNER, stored.id, timezone="UTC")
    await desk.sync_all()
    healed = await desk.event()
    assert healed.timezone == "Europe/Paris"
    assert (healed.starts_at, healed.rrule) == (stored.starts_at, stored.rrule)

    november = datetime(2026, 11, 2, 9, tzinfo=PARIS)
    found = await desk.service.occurrences(OWNER, november, november + timedelta(hours=9))
    assert [o.starts_at for o in found] == [november.astimezone(UTC)]
    _ = await desk.sync.cancel_occurrence(OWNER, healed.id, november)
    text = desk.servers.text(f"{WORK}a.ics")
    assert "EXDATE;TZID=Romance Standard Time:20261102T090000\r\n" in text


async def test_an_event_that_cannot_be_read_is_kept():
    desk = await _desk(_event())
    desk.servers.put(f"{WORK}a.ics", _event().replace("DTSTART:20260601T090000Z", "DTSTART:soon"))
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.removed_locally, result.skipped) == (0, 1)
    assert await desk.where() == ["Work"]


async def test_an_invitation_is_not_changed():
    desk = await _desk(_event(INVITED))
    event = await desk.event()
    desk.servers.addresses = [f"mailto:{ME}", "mailto:my.alias@x.example"]
    with pytest.raises(DavRefused, match="only the event's organizer"):
        _ = await desk.sync.update_event(OWNER, event.id, starts_at=NINE + timedelta(hours=1))
    with pytest.raises(DavRefused, match="only the event's organizer"):
        _ = await _later(desk, event.id)
    assert "PUT" not in {method for method, _ in desk.servers.seen}
    assert await desk.event() == event


async def test_an_invitation_can_still_be_declined():
    desk = await _desk(_event(INVITED))
    event = await desk.event()
    _ = await _cancel(desk, event.id)
    assert "EXDATE:20260603T090000Z" in desk.servers.text(f"{WORK}a.ics")
    await desk.sync.delete_event(OWNER, event.id)
    assert desk.servers.objects == {} and await desk.where() == []
    assert "PROPFIND" not in {method for method, _ in desk.servers.seen}


ALIASED = INVITED.replace("boss@", "My.Alias@")


async def test_an_event_organized_under_another_address_is_changed():
    desk = await _desk(_event(ALIASED))
    desk.servers.addresses = [f"mailto:{ME}", "MAILTO:my.alias@x.example"]
    edited = await desk.sync.update_event(OWNER, (await desk.event()).id, title="Mine")
    assert edited.title == "Mine" and "SUMMARY:Mine" in desk.servers.text(f"{WORK}a.ics")
    _ = await _later(desk, edited.id)
    assert await _shown(desk) == [15]


@pytest.mark.parametrize(
    ("principal", "status", "asked"),
    [
        ("/principals/me/", 503, 2),
        ("/principals/me/", 404, 2),
        (None, 207, 1),
        ("https://other.example.net/principals/me/", 207, 1),
        ("http://dav.example.com:8080/principals/me/", 207, 1),
        ("https://[broken/", 207, 1),
    ],
)
async def test_an_event_is_not_changed_when_the_server_does_not_say_whose_it_is(
    principal: str | None, status: int, asked: int
):
    desk = await _desk(_event(ALIASED))
    event = await desk.event()
    desk.servers.addresses = ["mailto:my.alias@x.example"]
    desk.servers.principal = principal
    if status != 207:
        desk.servers.fail("PROPFIND", status, "https://dav.example.com/principals/")
    with pytest.raises(DavRefused, match="only the event's organizer"):
        _ = await desk.sync.update_event(OWNER, event.id, title="Mine")
    sent = [url for method, url in desk.servers.seen if method == "PROPFIND"]
    assert len(sent) == asked
    assert all(url.startswith("https://dav.example.com/") for url in sent)
    assert "PUT" not in {method for method, _ in desk.servers.seen}
    assert await desk.event() == event


async def test_the_servers_account_address_is_checked_before_it_is_asked(
    monkeypatch: pytest.MonkeyPatch,
):
    desk = await _desk(_event(ALIASED))
    desk.servers.addresses = ["mailto:my.alias@x.example"]

    async def guard(url: str) -> None:
        if "/principals/" in url:
            raise SSRFError("refused")

    monkeypatch.setattr("services.calendar.dav.assert_public_url", guard)
    with pytest.raises(DavRefused, match="only the event's organizer"):
        _ = await _rename(desk, (await desk.event()).id)
    assert not any("/principals/" in url for _, url in desk.servers.seen)


async def test_a_change_the_server_quietly_undoes_is_reported():
    desk = await _desk(_event(ALIASED))
    event = await desk.event()
    desk.servers.addresses = ["mailto:my.alias@x.example"]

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


@pytest.mark.parametrize("status", [502, 503])
async def test_a_move_that_went_through_a_failing_gateway_is_seen(status: int):
    desk = await _desk(_event(GUESTS))
    event = await desk.event()
    home = await desk.calendar("Home", HOME)
    desk.servers.fail("MOVE", status, carried_out=True)
    moved = await desk.sync.update_event(OWNER, event.id, calendar_id=home)
    assert moved.calendar_id == home
    await desk.sync_all()
    assert await desk.where() == ["Home"] and len(desk.servers.objects) == 1


async def test_a_server_whose_gateway_refuses_every_move_has_the_event_copied():
    desk = await _desk(_event())
    event = await desk.event()
    home = await desk.calendar("Home", HOME)
    desk.servers.fail("MOVE", 502)
    _ = await desk.sync.update_event(OWNER, event.id, calendar_id=home)
    assert [url.startswith(HOME) for url in desk.servers.objects] == [True]

    guests = await _desk(_event(GUESTS))
    event = await guests.event()
    home = await guests.calendar("Home", HOME)
    guests.servers.fail("MOVE", 502)
    with pytest.raises(DavError, match="HTTP 502"):
        _ = await guests.sync.update_event(OWNER, event.id, calendar_id=home)
    assert list(guests.servers.objects) == [f"{WORK}a.ics"]
    assert await guests.event() == event


@pytest.mark.parametrize("unreachable", [True, False])
async def test_a_move_whose_arrival_cannot_be_seen_is_unknown(unreachable: bool):
    desk = await _desk(_event())
    event = await desk.event()
    home = await desk.calendar("Home", HOME)

    def silent(request: httpx2.Request) -> httpx2.Response | None:
        if request.method != "GET" or not str(request.url).startswith(HOME):
            return None
        if unreachable:
            raise httpx2.ConnectError("unreachable", request=request)
        return httpx2.Response(503)

    desk.servers.add_rule(silent)
    desk.servers.lose("MOVE", stay_down=False)
    with pytest.raises(OutcomeUnknown, match="see whether it arrived there; sync both"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=home)
    desk.servers.restore()
    await desk.sync_all()
    assert await desk.where() == ["Home"]


@pytest.mark.parametrize("failure", ["lost", "failed", "repeated", "late"])
async def test_a_copy_that_may_have_been_made_is_said_to_be_in_both(failure: str):
    desk = await _desk(_event())
    event = await desk.event()
    away = await desk.calendar("Away", ELSEWHERE)
    if failure == "lost":
        desk.servers.lose("PUT", stay_down=False)
    elif failure == "failed":
        desk.servers.fail("PUT", 500, carried_out=True)
    elif failure == "repeated":
        desk.servers.repeat("PUT")
    else:
        desk.servers.delaying = {"PUT"}
    if failure != "late":
        desk.servers.fail("GET", 503, ELSEWHERE)
    with pytest.raises(DavError, match="may now be in both calendars"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=away)

    desk.servers.restore()
    desk.servers.catch_up()
    _ = await desk.sync.update_event(OWNER, event.id, calendar_id=away)
    await desk.sync_all()
    assert await desk.where() == ["Away"] and len(desk.servers.objects) == 1


@pytest.mark.parametrize(("status", "readable"), [(412, True), (412, False), (403, True)])
async def test_a_move_whose_deletion_only_looked_refused_keeps_the_copy(
    status: int, readable: bool
):
    desk = await _desk(_event())
    event = await desk.event()
    away = await desk.calendar("Away", ELSEWHERE)
    desk.servers.fail("DELETE", status, WORK, carried_out=True)

    def unread(request: httpx2.Request) -> httpx2.Response | None:
        deleted = f"{WORK}a.ics" not in desk.servers.objects
        at_work = request.method == "GET" and str(request.url).startswith(WORK)
        return httpx2.Response(503) if at_work and deleted and not readable else None

    desk.servers.add_rule(unread)
    if readable:
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=away)
    else:
        with pytest.raises(DavError, match="may now be in both calendars"):
            _ = await desk.sync.update_event(OWNER, event.id, calendar_id=away)
    desk.servers.restore()
    await desk.sync_all()
    assert await desk.where() == ["Away"] and len(desk.servers.objects) == 1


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


@pytest.mark.parametrize("status", [503, 403])
@pytest.mark.parametrize("then", [_rename, _cancel, _delete])
async def test_a_change_after_a_failed_move_off_the_server_reaches_it(status: int, then: Act):
    desk = await _desk(_event())
    event = await desk.event()
    local = await desk.calendar("Local", None)
    desk.servers.fail("DELETE", status)
    with pytest.raises(DavError, match=f"HTTP {status}"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=local)
    assert await desk.event() == event

    desk.servers.restore()
    _ = await then(desk, event.id)
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.pulled_created, result.pulled_updated, result.pushed) == (0, 0, 0)
    if then is _delete:
        assert desk.servers.objects == {} and await desk.where() == []
    elif then is _rename:
        assert "SUMMARY:Daily" in desk.servers.text(f"{WORK}a.ics")
        assert (await desk.event()).title == "Daily"
    else:
        assert len((await desk.event()).exdates) == 1


async def test_a_deletion_made_after_the_move_gave_up_loses_nothing():
    desk = await _desk(_event())
    event = await desk.event()
    local = await desk.calendar("Local", None)
    desk.servers.delaying = {"DELETE"}
    with pytest.raises(DavError, match="sync, then move the event again"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=local)
    desk.servers.catch_up()
    assert desk.servers.objects == {}
    await desk.sync_all()
    assert await desk.where() == ["Work"] and len(desk.servers.objects) == 1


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


# --- an event that may be on the server --------------------------------------


async def _unsure_upload(desk: Desk, *, carried_out: bool) -> EventView:
    """A new series whose first upload got no answer."""
    own = await desk.service.create_event(
        OWNER, desk.work.id, title="Own", starts_at=NINE, timezone="UTC", rrule="FREQ=DAILY"
    )
    if carried_out:
        desk.servers.lose("PUT", stay_down=True)
    else:
        desk.servers.delaying = {"PUT"}
    with pytest.raises(DavError):
        await desk.sync_all()
    left = await desk.service.get_event(OWNER, own.id)
    assert (left.remote_href, left.unsure_href) == (None, f"{WORK}{own.uid}.ics")
    assert left.may_be_on_server
    return left


def _content(event: EventView) -> tuple[object, ...]:
    return event.title, event.exdates, event.overrides


async def _titles(desk: Desk) -> list[str]:
    return sorted(event.title for event in await desk.service.list_events(OWNER))


@pytest.mark.parametrize("act", [_rename, _cancel, _later, _delete])
@pytest.mark.parametrize("carried_out", [True, False])
async def test_a_change_after_an_unanswered_upload_is_not_undone(act: Act, carried_out: bool):
    desk = await _desk(_event())
    own = await _unsure_upload(desk, carried_out=carried_out)
    desk.servers.restore()
    desk.servers.delaying = set()
    _ = await act(desk, own.id)
    if act is _delete:
        await desk.sync_all()
        assert await _titles(desk) == ["Standup"] and len(desk.servers.objects) == 1
        return
    # The first try arrives after all, and finds the event already there.
    desk.servers.catch_up()
    made = await desk.service.get_event(OWNER, own.id)
    assert made.remote_href and made.unsure_href is None
    await desk.sync_all()
    after = await desk.service.get_event(OWNER, own.id)
    assert _content(after) == _content(made) != _content(own)
    assert len(desk.servers.objects) == 2


async def test_a_change_waits_while_it_is_not_known_where_the_event_is():
    desk = await _desk(_event())
    own = await _unsure_upload(desk, carried_out=True)
    for act in (_rename, _cancel, _later, _delete):
        with pytest.raises(DavError, match="so nothing was changed; try again once"):
            _ = await act(desk, own.id)
        assert await desk.service.get_event(OWNER, own.id) == own


async def test_a_failed_retry_does_not_settle_the_try_before_it():
    desk = await _desk(_event())
    own = await _unsure_upload(desk, carried_out=False)
    desk.servers.delaying = set()
    desk.servers.fail("PUT", 503)
    with pytest.raises(DavError, match="so nothing was changed"):
        _ = await _rename(desk, own.id)
    assert await desk.service.get_event(OWNER, own.id) == own
    desk.servers.restore()
    desk.servers.catch_up()
    _ = await _rename(desk, own.id)
    await desk.sync_all()
    assert await _titles(desk) == ["Daily", "Standup"]


async def test_a_copy_that_someone_changed_since_is_not_written_over():
    desk = await _desk(_event())
    own = await _unsure_upload(desk, carried_out=True)
    desk.servers.restore()
    address = f"{WORK}{own.uid}.ics"
    theirs = desk.servers.text(address).replace("SUMMARY:Own", "SUMMARY:Theirs")
    desk.servers.put(address, theirs)
    with pytest.raises(DavRefused, match="sync, then try again"):
        _ = await _rename(desk, own.id)
    assert desk.servers.text(address) == theirs
    await desk.sync_all()
    assert await _titles(desk) == ["Standup", "Theirs"]


async def test_an_event_its_server_does_not_want_is_edited_here():
    desk = await _desk(_event())
    own = await _unsure_upload(desk, carried_out=False)
    desk.servers.delaying, desk.servers.late = set(), []
    desk.servers.fail("PUT", 403)
    edited = await _rename(desk, own.id)
    assert isinstance(edited, EventView) and not edited.may_be_on_server
    assert edited.title == "Daily"


async def test_an_upload_that_never_left_leaves_no_doubt():
    desk = await _desk(_event())
    own = await desk.service.create_event(OWNER, desk.work.id, title="Own", starts_at=NINE)

    def unreachable(request: httpx2.Request) -> httpx2.Response | None:
        if request.method == "PUT":
            raise httpx2.ConnectError("unreachable", request=request)
        return None

    desk.servers.add_rule(unreachable)
    with pytest.raises(DavError, match="could not reach"):
        await desk.sync_all()
    assert not (await desk.service.get_event(OWNER, own.id)).may_be_on_server
    _ = await _rename(desk, own.id)


@pytest.mark.parametrize("act", [_rename, _cancel, _later])
@pytest.mark.parametrize("deleted", [True, False])
async def test_a_change_after_an_unanswered_move_off_the_server_is_not_undone(
    act: Act, deleted: bool
):
    desk = await _desk(_event())
    event = await desk.event()
    local = await desk.calendar("Local", None)
    if deleted:
        desk.servers.lose("DELETE", stay_down=True)
    else:
        desk.servers.delaying = {"DELETE"}
    with pytest.raises(DavError, match="sync, then move the event again"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=local)
    assert (await desk.event()).unsure_href == f"{WORK}a.ics"

    desk.servers.restore()
    desk.servers.delaying = set()
    _ = await act(desk, event.id)
    made = await desk.event()
    # The deletion, if it was only slow, no longer matches the copy.
    desk.servers.catch_up()
    await desk.sync_all()
    assert _content(await desk.event()) == _content(made) != _content(event)
    assert len(desk.servers.objects) == 1


async def test_a_calendar_linked_elsewhere_forgets_where_an_event_may_be():
    desk = await _desk(_event())
    own = await _unsure_upload(desk, carried_out=False)
    _ = await desk.service.update_calendar(OWNER, desk.work.id, caldav_url=ELSEWHERE)
    assert not (await desk.service.get_event(OWNER, own.id)).may_be_on_server


# --- what a server's document can hold ----------------------------------------


def _with_dates(*dates: str, extra: str = "") -> str:
    """The daily series with overrides, each given as its lines."""
    events = "".join(f"BEGIN:VEVENT\r\nUID:a@remote\r\n{date}END:VEVENT\r\n" for date in dates)
    return _event(extra).replace("END:VCALENDAR", f"{events}END:VCALENDAR")


MOVED = (
    "RECURRENCE-ID:20260608T090000Z\r\nSUMMARY:Moved\r\n"
    + "DTSTART:20260608T150000Z\r\nDURATION:PT1H\r\n"
)


async def test_a_date_moved_in_another_app_shows_where_it_was_moved_to():
    desk = await _desk(_event())
    desk.servers.put(f"{WORK}a.ics", _with_dates(MOVED))
    await desk.sync_all()
    assert await _shown(desk) == [15]
    # And back, when the other app takes the change away again.
    desk.servers.put(f"{WORK}a.ics", _event())
    await desk.sync_all()
    assert await _shown(desk) == [9]


async def test_a_series_stored_without_its_changed_dates_learns_them_from_an_unchanged_copy():
    desk = await _desk(_with_dates(MOVED))
    event = await desk.event()
    _ = await desk.service.update_event(OWNER, event.id, overrides=())
    _ = await desk.service.record_copy(
        OWNER, event.id, href=event.remote_href, etag=event.remote_etag
    )
    assert await _shown(desk) == [9]
    await desk.sync_all()
    assert await _shown(desk) == [15]

    # The move to a calendar without a server reads them too.
    _ = await desk.service.update_event(OWNER, event.id, overrides=())
    _ = await desk.service.record_copy(
        OWNER, event.id, href=event.remote_href, etag=event.remote_etag
    )
    local = await desk.calendar("Local", None)
    _ = await desk.sync.update_event(OWNER, event.id, calendar_id=local)
    assert await _shown(desk) == [15] and desk.servers.objects == {}


def _before_changed_dates(desk: Desk, event: EventView, at: Override | None = None) -> None:
    """Store an event as it was before changed dates were: without them, and where only dates of
    a series are held, as the plain event ``at`` the time one of them shows."""
    with Session(desk.service.engine) as session:
        for override in session.exec(select(CalendarOverride)).all():
            session.delete(override)
        row = session.get_one(CalendarEvent, event.id)
        row.changed_dates_read = False
        if at is not None:
            row.starts_at, row.ends_at, row.exdates = at.starts_at, at.ends_at, []
        session.add(row)
        session.commit()


def _only_dates(*dates: str) -> str:
    """A document with dates of a series and without the series."""
    whole = _with_dates(*dates)
    end = "END:VEVENT\r\n"
    series = whole[whole.index("BEGIN:VEVENT") : whole.index(end) + len(end)]
    return whole.replace(series, "", 1)


@pytest.mark.parametrize("stored", [0, 1])
@pytest.mark.parametrize("backwards", [False, True])
async def test_an_invitation_to_some_dates_stored_as_one_gets_the_others(
    stored: int, backwards: bool
):
    later = MOVED.replace("0608T09", "0610T09").replace("0608T15", "0610T09")
    dates = [MOVED, later]
    desk = await _desk(_only_dates(*(reversed(dates) if backwards else dates)))
    event = await desk.event()
    _before_changed_dates(desk, event, event.overrides[stored])
    window = (NINE, NINE + timedelta(days=30))
    assert len(await desk.service.occurrences(OWNER, *window)) == 1

    await desk.sync_all()
    found = await desk.service.occurrences(OWNER, *window)
    assert [(o.starts_at.day, o.starts_at.hour) for o in found] == [(8, 15), (10, 9)]
    assert (await desk.event()).overrides == event.overrides
    await _unchanged_by_sync(desk)


def _date_first(date: str = MOVED) -> str:
    """The daily series with a changed date ahead of it, as some servers write one."""
    whole = _with_dates(date)
    series = whole[whole.index("BEGIN:VEVENT") : whole.index("END:VEVENT\r\n") + 12]
    return whole.replace(series, "", 1).replace("END:VCALENDAR", f"{series}END:VCALENDAR")


async def _upgraded(document: str, **row: object) -> Desk:
    """A desk whose database comes from before changed dates, where the one event was stored from
    the first `VEVENT` of ``document`` alone: `MOVED`, unless ``row`` says otherwise."""
    engine = make_engine("sqlite:///:memory:")
    init_db_at(engine, "f3a8d06b92c7")
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    at = "2026-06-01 00:00:00"
    calendar = {
        "id": "work",
        "owner_id": OWNER,
        "name_enc": vault.encrypt_str("Work"),
        "tone": "nominal",
        "caldav_url": WORK,
        "caldav_username_enc": vault.encrypt_str(ME),
        "caldav_password_enc": vault.encrypt_str("pw"),
        "read_only": False,
        "created_at": at,
        "updated_at": at,
    }
    event = {
        "id": "event",
        "owner_id": OWNER,
        "calendar_id": "work",
        "uid": "a@remote",
        "title_enc": vault.encrypt_str("Moved"),
        "starts_at": "2026-06-08 15:00:00",
        "ends_at": "2026-06-08 16:00:00",
        "timezone": "UTC",
        "all_day": False,
        "exdates": "[]",
        "remote_href": f"{WORK}a.ics",
        "remote_etag": '"1"',
        "created_at": at,
        "updated_at": at,
        **row,
    }
    with Session(engine) as session:
        for table, values in (("calendars", calendar), ("calendar_events", event)):
            named = ", ".join(f":{name}" for name in values)
            statement = text(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({named})")
            _ = session.connection().execute(statement, values)
        session.commit()
    init_db(engine)

    service, servers = CalendarService(engine, vault), Servers()
    servers.put(f"{WORK}a.ics", document)
    work = await service.get_calendar(OWNER, "work")
    return Desk(service, servers, _syncer(service, servers), work)


def _says_the_same(one: EventView, other: EventView) -> bool:
    own = {"id": "", "calendar_id": "", "created_at": NINE, "updated_at": NINE}
    return replace(one, **own) == replace(other, **own)


@pytest.mark.parametrize(
    ("date", "row"),
    [
        (MOVED, {}),
        (f"{MOVED}RRULE:FREQ=DAILY\r\n", {"rrule": "FREQ=DAILY"}),
        (f"{MOVED}STATUS:CANCELLED\r\n", {}),
        # At the time of the series' own first date, which tells the two apart by nothing.
        (
            MOVED.replace("0608T", "0601T").replace("T15", "T09") + "RRULE:FREQ=DAILY\r\n",
            {
                "rrule": "FREQ=DAILY",
                "starts_at": "2026-06-01 09:00:00",
                "ends_at": "2026-06-01 10:00:00",
            },
        ),
    ],
)
async def test_a_series_stored_as_the_changed_date_ahead_of_it_is_whole_after_the_upgrade(
    date: str, row: dict[str, object]
):
    document = _date_first(date)
    desk = await _upgraded(document, **row)
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.pulled_created, result.skipped, result.pushed) == (0, 0, 0)
    fresh = await (await _desk(document)).event()
    assert (fresh.title, fresh.starts_at, fresh.rrule) == ("Standup", NINE, "FREQ=DAILY")
    assert _says_the_same(await desk.event(), fresh)
    await _unchanged_by_sync(desk)


async def _move_away(desk: Desk, event_id: str) -> object:
    home = await desk.calendar("Home", HOME)
    return await desk.sync.update_event(OWNER, event_id, calendar_id=home)


async def _take_off(desk: Desk, event_id: str) -> object:
    local = await desk.calendar("Local", None)
    return await desk.sync.update_event(OWNER, event_id, calendar_id=local)


@pytest.mark.parametrize("act", [_rename, _delete, _move_away, _take_off])
@pytest.mark.parametrize("synced", [False, True])
@pytest.mark.parametrize(
    ("document", "row"),
    [
        (_date_first(), {}),
        # Moved here before the upgrade, so that no sync can tell which date it was.
        (_date_first(), {"starts_at": "2026-06-08 11:00:00"}),
        (_date_first(f"{MOVED}RRULE:FREQ=DAILY\r\n"), {"rrule": "FREQ=DAILY"}),
        # Its rule was taken away here.
        (_event(), {"starts_at": "2026-06-01 09:00:00", "ends_at": "2026-06-01 10:00:00"}),
    ],
)
async def test_a_change_never_reaches_dates_that_are_not_shown(
    act: Act, synced: bool, document: str, row: dict[str, object]
):
    desk = await _upgraded(document, **row)
    if synced:
        await desk.sync_all()
    fresh = await (await _desk(document)).event()
    if not _says_the_same(await desk.event(), fresh):
        held = dict(desk.servers.objects)
        with pytest.raises(DavRefused, match="more dates of this event than were shown here"):
            _ = await act(desk, "event")
        assert desk.servers.objects == held
        assert {method for method, _ in desk.servers.seen} <= {"GET", "REPORT"}
    assert _says_the_same(await desk.event(), fresh)
    # What is shown now is what a second try is about.
    _ = await _delete(desk, "event")
    assert desk.servers.objects == {} and await desk.service.list_events(OWNER) == []


@pytest.mark.parametrize("act", [_rename, _delete])
async def test_an_event_with_dates_only_its_server_can_hold_is_left_to_it(act: Act):
    desk = await _desk(_event("RDATE:20260605T090000Z\r\n", rule=""))
    event, held = await desk.event(), dict(desk.servers.objects)
    with pytest.raises(DavRefused, match="than can be shown here.*where the calendar is kept"):
        _ = await act(desk, event.id)
    assert desk.servers.objects == held and await desk.event() == event


async def test_a_series_whose_rule_cannot_be_read_is_not_deleted_as_one_event():
    desk = await _upgraded(_event(rule="RRULE:FREQ=DAILY;INTERVAL=0\r\n"))
    await desk.sync_all()
    with pytest.raises(DavRefused, match="than can be shown here"):
        _ = await _delete(desk, "event")
    assert len(desk.servers.objects) == 1 and len(await desk.service.list_events(OWNER)) == 1


async def test_an_event_with_an_empty_rule_or_listed_twice_is_one_date():
    plain = _event(rule="RRULE:\r\n")
    event = plain[plain.index("BEGIN:VEVENT") : plain.index("END:VCALENDAR")]
    for document in (plain, plain.replace(event, event * 2)):
        desk = await _desk(document)
        _ = await _delete(desk, (await desk.event()).id)
        assert desk.servers.objects == {}


async def test_an_event_stored_without_an_end_in_reach_gets_one():
    endless = _event(rule="").replace("DURATION:PT1H", "DTEND:99991231T000000Z")
    desk = await _upgraded(endless, starts_at="2026-06-01 09:00:00", ends_at="9999-12-31 00:00:00")
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert result.skipped == 0 and await _shown(desk) == [9]
    _ = await _rename(desk, "event")
    assert (await desk.event()).ends_at.year == 9998
    assert "DTEND:99991231T000000Z" in desk.servers.text(f"{WORK}a.ics")


async def test_a_series_with_an_empty_list_of_cancelled_dates_is_whole():
    desk = await _desk(_event("EXDATE:\r\n"))
    assert (await desk.sync.sync(OWNER, desk.work.id)).skipped == 0
    event_id = (await desk.event()).id
    _ = await _later(desk, event_id)
    _ = await desk.sync.update_event(OWNER, event_id, starts_at=NINE + timedelta(hours=1))
    assert await _shown(desk) == [15]
    await _unchanged_by_sync(desk)


async def test_a_cancelled_date_that_comes_back_after_the_upgrade_shows():
    desk = await _desk(_event("EXDATE:20260608T090000Z\r\n"))
    _before_changed_dates(desk, await desk.event())
    assert await _shown(desk) == []
    desk.servers.put(f"{WORK}a.ics", _event())
    await desk.sync_all()
    assert await _shown(desk) == [9]


async def test_an_unreadable_event_does_not_stop_the_others_from_syncing():
    desk = await _desk(_event())
    extreme = MOVED.replace("DTSTART:20260608T150000Z", "DTSTART;TZID=Asia/Tokyo:00010101T000000")
    desk.servers.put(f"{WORK}a.ics", _with_dates(extreme))
    for name, line in (("b", "DURATION:soon"), ("c", "DURATION:PT2H")):
        event = _event().replace("a@remote", f"{name}@remote").replace("DURATION:PT1H", line)
        desk.servers.put(f"{WORK}{name}.ics", event)
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.pulled_created, result.skipped, result.removed_locally) == (1, 2, 0)
    assert len(await desk.service.list_events(OWNER)) == 2


async def test_a_change_that_would_make_the_copy_too_large_to_read_is_refused():
    attached = f"ATTACH;ENCODING=BASE64;VALUE=BINARY:{'QUJD' * 750_000}\r\n"
    desk = await _desk(_event(attached))
    event_id = (await desk.event()).id
    _ = await _later(desk, event_id)
    event, text = await desk.event(), desk.servers.text(f"{WORK}a.ics")
    with pytest.raises(DavRefused, match="more than 8 MB"):
        _ = await desk.sync.change_occurrence(OWNER, event_id, NINE, title="Second")
    assert await desk.event() == event and desk.servers.text(f"{WORK}a.ics") == text
    await desk.sync.delete_event(OWNER, event_id)
    assert desk.servers.objects == {}


async def test_the_last_date_here_is_not_cancelled_on_the_server_first():
    """The server's copy has extra dates that aren't known here."""
    extra = MOVED.replace("RECURRENCE-ID:20260608T09", "RECURRENCE-ID:20260608T20")
    lines = "RDATE:20260608T200000Z,20260609T200000Z\r\nEXDATE:20260601T090000Z\r\n"
    desk = await _desk(_with_dates(extra).replace("RRULE:FREQ=DAILY\r\n", lines))
    event = await desk.event()
    assert [date.title for date in event.overrides] == ["Moved"]
    with pytest.raises(ValueError, match="last date"):
        _ = await desk.sync.cancel_occurrence(OWNER, event.id, EIGHTH.replace(hour=20))
    assert "PUT" not in {method for method, _ in desk.servers.seen}


async def test_a_date_named_without_a_zone_keeps_one_override():
    paris = _with_dates(MOVED.replace("T090000Z", "T090000")).replace(
        "DTSTART:20260601T090000Z", "DTSTART;TZID=Europe/Paris:20260601T090000"
    )
    desk = await _desk(paris)
    event = await desk.event()
    seven = EIGHTH.replace(hour=7)
    assert await _shown(desk) == [15]
    _ = await desk.sync.change_occurrence(OWNER, event.id, seven, title="Again")
    assert desk.servers.text(f"{WORK}a.ics").count("RECURRENCE-ID") == 1
    await _unchanged_by_sync(desk)
    # Moved with its series, it says which clock it means.
    _ = await desk.sync.update_event(OWNER, event.id, starts_at=NINE)
    text = desk.servers.text(f"{WORK}a.ics")
    assert "RECURRENCE-ID;TZID=Europe/Paris:20260608T110000" in text
    await _unchanged_by_sync(desk)
    _ = await desk.sync.cancel_occurrence(OWNER, event.id, EIGHTH)
    assert "RECURRENCE-ID" not in desk.servers.text(f"{WORK}a.ics")
    assert await _shown(desk) == []


async def test_dates_of_a_series_with_one_that_cannot_be_told_are_left_to_the_server():
    unclear = MOVED.replace("T090000Z", "T100000")
    paris = _with_dates(unclear).replace("DTSTART:20260601T090000Z",
                                         "DTSTART;TZID=Europe/Paris:20260601T090000")  # fmt: skip
    desk = await _desk(_event())
    desk.servers.put(f"{WORK}a.ics", paris)
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert result.skipped == 1 and await _shown(desk) == [7]
    text = desk.servers.text(f"{WORK}a.ics")
    with pytest.raises(DavRefused, match="can't be told which date"):
        _ = await desk.sync.cancel_occurrence(
            OWNER, (await desk.event()).id, EIGHTH.replace(hour=7)
        )
    assert desk.servers.text(f"{WORK}a.ics") == text


@pytest.mark.parametrize(
    "document",
    [
        _with_dates(MOVED, extra="EXDATE:20260608T090000Z\r\n"),
        _with_dates(MOVED + "STATUS:CANCELLED\r\n"),
    ],
)
async def test_a_date_that_is_changed_and_cancelled_does_not_show(document: str):
    desk = await _desk(document)
    event = await desk.event()
    assert await _shown(desk) == [] and event.exdates == [EIGHTH.isoformat()]
    with pytest.raises(ValueError, match="was deleted from the series"):
        _ = await _later(desk, event.id)
    # Nothing that shows is lost with it.
    local = await desk.calendar("Local", None)
    _ = await desk.sync.update_event(OWNER, event.id, calendar_id=local)
    assert await _shown(desk) == []


async def test_a_change_to_every_later_date_is_kept_to_its_own_and_said():
    onward = MOVED.replace("RECURRENCE-ID:", "RECURRENCE-ID;RANGE=THISANDFUTURE:")
    desk = await _desk(_event())
    desk.servers.put(f"{WORK}a.ics", _with_dates(onward))
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.pulled_updated, result.skipped) == (1, 1)
    assert await _shown(desk) == [15]
    event = await desk.event()
    local = await desk.calendar("Local", None)
    for change in (
        desk.sync.change_occurrence(OWNER, event.id, EIGHTH, title="Mine"),
        _cancel(desk, event.id),
        desk.sync.update_event(OWNER, event.id, starts_at=NINE + timedelta(minutes=5)),
    ):
        with pytest.raises(DavRefused, match="changes partway"):
            _ = await change
    with pytest.raises(DavRefused, match="only its server can hold"):
        _ = await desk.sync.update_event(OWNER, event.id, calendar_id=local)
    assert await desk.event() == event


async def test_every_date_of_an_invitation_to_only_some_shows():
    dates = [
        f"RECURRENCE-ID:202606{day}T090000Z\r\nDTSTART:202606{day}T{hour}0000Z\r\n{INVITED}"
        for day, hour in (("08", "09"), ("09", "11"))
    ]
    desk = await _desk(_only_dates(*dates))
    event = await desk.event()
    found = await desk.service.occurrences(OWNER, NINE, NINE + timedelta(days=30))
    assert [(o.starts_at.day, o.starts_at.hour) for o in found] == [(8, 9), (9, 11)]
    assert all(o.recurring for o in found)
    with pytest.raises(DavRefused, match="decline them all"):
        await desk.sync.delete_event(OWNER, event.id)
    with pytest.raises(DavRefused, match="delete it where the calendar is kept"):
        _ = await desk.sync.cancel_occurrence(OWNER, event.id, EIGHTH)
    with pytest.raises(ValueError, match="change them one at a time"):
        _ = await desk.sync.update_event(OWNER, event.id, starts_at=NINE)
    await _unchanged_by_sync(desk)


async def test_a_changed_date_outside_the_rule_is_changed_and_deleted_too():
    """As one that an extra date (`RDATE`) added."""
    extra = MOVED.replace("RECURRENCE-ID:20260608T09", "RECURRENCE-ID:20260608T20")
    desk = await _desk(_with_dates(extra, extra="RDATE:20260608T200000Z\r\n"))
    event_id, twenty = (await desk.event()).id, EIGHTH.replace(hour=20)
    assert await _shown(desk) == [9, 15]
    _ = await desk.sync.change_occurrence(
        OWNER, event_id, twenty, starts_at=EIGHTH.replace(hour=16)
    )
    assert await _shown(desk) == [9, 16]
    await _unchanged_by_sync(desk)
    _ = await desk.sync.cancel_occurrence(OWNER, event_id, twenty)
    assert await _shown(desk) == [9]
    assert "EXDATE:20260608T200000Z" in desk.servers.text(f"{WORK}a.ics")
    await _unchanged_by_sync(desk)


async def test_a_series_made_here_is_uploaded_with_its_changed_dates():
    desk = await _desk(_event())
    own = await desk.service.create_event(
        OWNER, desk.work.id, title="Own", starts_at=NINE, timezone="UTC", rrule="FREQ=DAILY"
    )
    _ = await _later(desk, own.id)
    assert desk.servers.seen == []
    await desk.sync_all()
    assert "RECURRENCE-ID:20260608T090000Z" in desk.servers.text(f"{WORK}{own.uid}.ics")
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.pulled_updated, result.pushed) == (0, 0)
    assert await _shown(desk) == [9, 15]


@pytest.mark.parametrize("target", [HOME, ELSEWHERE, None])
async def test_a_moved_series_keeps_its_changed_dates(target: str | None):
    desk = await _desk(_event())
    event = await desk.event()
    _ = await _later(desk, event.id)
    other = await desk.calendar("Other", target)
    moved = await desk.sync.update_event(OWNER, event.id, calendar_id=other)
    assert len(moved.overrides) == 1
    await desk.sync_all()
    assert await _shown(desk) == [15] and await desk.where() == ["Other"]


# --- any changes, in any order -------------------------------------------------


def _random_series(rng: random.Random) -> str:
    """A series that crosses a clock change in Madrid, or one of whole days."""
    month, day = rng.choice([(3, 20), (10, 16), (6, 1)])
    rule = rng.choice(["FREQ=DAILY", "FREQ=DAILY;COUNT=25", "FREQ=WEEKLY", "FREQ=DAILY;INTERVAL=2"])
    if rng.random() < 0.3:
        times = f"DTSTART;VALUE=DATE:2026{month:02d}{day:02d}\r\nDURATION:P{rng.randint(1, 2)}D\r\n"
    else:
        named, hour = f";TZID=Europe/Madrid:2026{month:02d}{day:02d}", rng.choice([1, 2, 9, 22])
        ends = rng.choice([f"DTEND{named}T{hour + 1:02d}1500", "DURATION:PT45M"])
        times = f"DTSTART{named}T{hour:02d}3000\r\n{ends}\r\n"
    old = "DTSTART:20260601T090000Z\r\nDURATION:PT1H\r\n"
    return _event(GUESTS + ALARM, rule=f"RRULE:{rule}\r\n").replace(old, times)


async def _random_change(
    rng: random.Random, desk: Desk, event: EventView
) -> Callable[[str], Coroutine[object, object, object]]:
    """A change that can be made to any event like this one, by its id."""
    shift = timedelta(days=rng.randint(-3, 3))
    if not event.all_day:
        shift += timedelta(minutes=rng.choice([0, 30, 90, -240]))
    what = rng.random()
    if what < 0.15:
        begins, ends = event.starts_at + shift, event.ends_at + shift
        may_go = [each.original_start for each in event.overrides]
        return lambda event_id: desk.sync.update_event(
            OWNER, event_id, starts_at=begins, ends_at=ends, drop_changed_dates=may_go
        )
    if what < 0.25:
        title = rng.choice(["Standup", "Daily; all", "Review"])
        return lambda event_id: desk.sync.update_event(OWNER, event_id, title=title)

    span = (event.starts_at - timedelta(days=5), event.starts_at + timedelta(days=120))
    dates = [o for o in await desk.service.occurrences(OWNER, *span) if o.event_id == event.id]
    date = rng.choice(dates)
    if what < 0.45:
        return lambda event_id: desk.sync.cancel_occurrence(OWNER, event_id, date.original_start)
    edit = DateEdit()
    if rng.random() < 0.6:
        edit["starts_at"] = date.starts_at + shift
    if rng.random() < 0.4:
        edit["title"] = rng.choice(["Standup", "Moved, once", "É" * 50])
    if rng.random() < 0.3:
        edit["location"] = rng.choice(["Room 2", ""])
    if rng.random() < 0.2:
        edit["ends_at"] = date.ends_at + timedelta(days=1)
    if not date.all_day and rng.random() < 0.2:
        edit["timezone"] = "America/New_York"
    return lambda event_id: desk.sync.change_occurrence(
        OWNER, event_id, date.original_start, **edit
    )


async def _shows(desk: Desk, event_id: str, start: datetime, end: datetime) -> list[Shown]:
    return sorted(
        (o.starts_at, o.ends_at, o.title)
        for o in await desk.service.occurrences(OWNER, start, end)
        if o.event_id == event_id and o.starts_at >= start
    )


@pytest.mark.parametrize("seed", range(24))
async def test_the_server_the_store_and_another_expansion_agree(seed: int):
    """The same changes to a synced series and to its twin on a calendar without a server."""
    rng = random.Random(seed)
    desk = await _desk(_random_series(rng))
    event = await desk.event()
    local = await desk.calendar("Local", None)
    document = desk.servers.text(f"{WORK}a.ics").encode()
    _ = await import_into(desk.service, OWNER, local, document)
    twin = next(e for e in await desk.service.list_events(OWNER) if e.calendar_id == local)

    made = 0
    for _ in range(14):
        change = await _random_change(rng, desk, event)
        failures: list[bool] = []
        for event_id in (event.id, twin.id):
            try:
                _ = await change(event_id)
                failures.append(False)
            except DavRefused, ValueError:
                failures.append(True)
        event = await desk.service.get_event(OWNER, event.id)
        twin = await desk.service.get_event(OWNER, twin.id)
        assert len(set(failures)) == 1, "one place took a change that the other refused"
        made += not failures[0]
        assert event.overrides == twin.overrides
        assert sorted(event.exdates) == sorted(twin.exdates)

        text = desk.servers.text(f"{WORK}a.ics")
        assert text.count("ORGANIZER") == text.count("BEGIN:VALARM") == text.count("BEGIN:VEVENT")
        start = event.starts_at - timedelta(days=rng.randint(0, 6))
        for days in (3, 60):
            window = (start, start + timedelta(days=days))
            shows = await _shows(desk, event.id, *window)
            assert shows == await _shows(desk, twin.id, *window) == shown_in(text, *window)

    assert made > 5
    result = await desk.sync.sync(OWNER, desk.work.id)
    assert (result.pulled_updated, result.pushed, result.skipped) == (0, 0, 0)
    assert await desk.service.get_event(OWNER, event.id) == event
    # Out to a file and in again, nothing is different.
    copy = await desk.calendar("Copy", None)
    _ = await import_into(
        desk.service, OWNER, copy, await export_calendar(desk.service, OWNER, local)
    )
    again = next(e for e in await desk.service.list_events(OWNER) if e.calendar_id == copy)
    assert again.overrides == twin.overrides and again.exdates == twin.exdates


# --- the workspace locks -----------------------------------------------------


LOGIN = {"password": "correct horse"}


def _to(name: str, url: str | None) -> Act:
    async def move(desk: Desk, event_id: str) -> object:
        target = await desk.calendar(name, url)
        return await desk.sync.update_event(OWNER, event_id, calendar_id=target)

    return move


LONG_ACTS = pytest.mark.parametrize(
    ("act", "method", "ends"),
    [
        (_later, "PUT", "Work"),
        (_to("Local", None), "DELETE", "Local"),
        (_to("Home", HOME), "MOVE", "Home"),
        (_to("Away", ELSEWHERE), "PUT", "Away"),
        (_to("Away", ELSEWHERE), "DELETE", "Away"),
    ],
)


@dataclass
class Locking:
    """An app being locked while a change waits at the server."""

    client: httpx2.AsyncClient
    app: FastAPI
    desk: Desk
    gate: Gate
    changing: asyncio.Task[object]
    locked: asyncio.Task[httpx2.Response]
    engine: Engine

    @classmethod
    async def during(
        cls, client: httpx2.AsyncClient, app: FastAPI, act: Act, method: str, gate: Gate
    ) -> Locking:
        assert (await client.post("/setup", json=LOGIN)).status_code == 200
        state = app_state(app)
        desk = await _desk_on(state.calendar, _event())
        desk.servers.held[method] = gate

        async def change() -> object:
            return await act(desk, (await desk.event()).id)

        changing = asyncio.create_task(change())
        _ = await gate.reached.wait()
        locked = asyncio.create_task(client.post("/auth/lock"))
        return cls(client, app, desk, gate, changing, locked, state.db_engine)

    async def unlocked(self) -> Desk:
        """The same calendars once the lock is done and the operator is back, synced."""
        assert (await self.locked).status_code == 200
        assert not app_state(self.app).vault.is_unlocked
        assert "Connections in pool: 0" in self.engine.pool.status()
        assert (await self.client.post("/auth/login", json=LOGIN)).status_code == 200
        service = app_state(self.app).calendar
        assert service is not self.desk.service
        desk = replace(self.desk, service=service, sync=_syncer(service, self.desk.servers))
        await desk.sync_all()
        return desk


@LONG_ACTS
async def test_a_change_under_way_finishes_before_the_workspace_locks(
    act: Act, method: str, ends: str, tmp_path: Path
):
    async with client_app(auth_enabled=True, passphrase=None, home=tmp_path) as (client, app):
        locking = await Locking.during(client, app, act, method, Gate())
        await asyncio.sleep(0.05)
        assert not locking.locked.done() and not locking.changing.done()
        locking.gate.opened.set()
        _ = await locking.changing

        desk = await locking.unlocked()
        assert set(await desk.where()) == {ends}
        assert await _shown(desk) == [15 if act is _later else 9]


@LONG_ACTS
@pytest.mark.parametrize("carried_out", [True, False])
async def test_a_change_that_outlasts_the_lock_loses_nothing(
    act: Act,
    method: str,
    ends: str,
    carried_out: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("HEPHAESTUS_SHUTDOWN_DRAIN_TIMEOUT_S", "0.05")
    async with client_app(auth_enabled=True, passphrase=None, home=tmp_path) as (client, app):
        gate = Gate(carried_out=carried_out)
        locking = await Locking.during(client, app, act, method, gate)
        with pytest.raises(OutcomeUnknown, match="locked before .* unlock it and sync"):
            _ = await asyncio.wait_for(locking.changing, 10)

        desk = await locking.unlocked()
        hour = 15 if act is _later and carried_out else 9
        assert hour in await _shown(desk)
        assert set(await desk.where()) <= {"Work", ends}
        if act is _later:
            _ = await _later(desk, (await desk.event()).id)
            assert await _shown(desk) == [15]


async def test_a_change_that_waits_while_the_workspace_locks_is_not_started(tmp_path: Path):
    async with client_app(auth_enabled=True, passphrase=None, home=tmp_path) as (client, app):
        gate = Gate()
        locking = await Locking.during(client, app, _rename, "PUT", gate)
        waiting = asyncio.create_task(_delete(locking.desk, (await locking.desk.event()).id))
        await asyncio.sleep(0.05)
        gate.opened.set()
        with pytest.raises(CalendarBusy, match="being locked"):
            _ = await waiting
        _ = await locking.changing
        assert (await (await locking.unlocked()).event()).title == "Daily"
