"""The calendar surface (`CAL-1..3`) — calendars, events, ICS files, sync, NL entry.

Thin over `services/calendar`: parse, delegate, map. Out-shapes are camelCase, matching
the app's other newer surfaces (corpus/uploads/tasks/notifications) and the
frontend's own calendar contract.

Two shapes are worth knowing before reading the handlers:

- **An event and an occurrence are different things.** ``/calendar/events`` returns the
  stored events (a recurring series is *one*), while ``/calendar/occurrences`` returns the
  expanded instances between two moments — what a calendar grid renders. Only the second
  requires a window, because that window is what bounds an open-ended rule.
- **One date and the whole series are two things to change or delete.** ``/calendar/events/{id}``
  is the series; ``/calendar/events/{id}/occurrences?originalStart=…`` is one instance of it,
  named by the ``originalStart`` its occurrence came with, which it keeps when it is moved.

The domain layer raises ``ValueError`` for malformed input and `DavError` or `SSRFError` for a
calendar's server; both are mapped here (422 / 502) rather than anywhere below. An edit of a
series that would lose dates changed on their own is a 428 until it says it may.
"""

from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse

from core.exceptions import DegradedCapabilityError, SSRFError
from models.calendar import DEFAULT_TIMEZONE
from routes import deps
from routes.camel import CamelModel
from routes.deps import OPERATOR_ID
from services.calendar import CalendarView, EventView, OccurrenceView
from services.calendar.caldav import CalDavSync, SyncResult
from services.calendar.dav import DavError
from services.calendar.exclusive import CalendarBusy
from services.calendar.ics import ICS_MEDIA_TYPE
from services.calendar.ics_files import export_calendar, import_into
from services.calendar.limits import calendar_instant
from services.calendar.nl import EventDraft
from services.calendar.occurrences import changed_dates, lone_date
from services.calendar.overrides import ChangedDatesLost
from services.calendar.remote import failure_reason

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/calendar", tags=["calendar"])

# The default span of an unbounded occurrences query — a month either side of now, so the
# common "show me the calendar" call needs no parameters and still can't ask the expander
# for an unbounded walk.
_DEFAULT_WINDOW = timedelta(days=31)
# A ceiling on how wide a window a caller may ask for. Recurrence expansion is linear in
# the window, so an unbounded range is the one way this surface could be made expensive.
_MAX_WINDOW = timedelta(days=1100)
_MAX_ICS_BYTES = 8 * 1024 * 1024


# --- wire shapes ----------------------------------------------------------


class CalendarOut(CamelModel):
    id: str
    name: str
    tone: str
    synced: bool
    sync_url: str | None = None
    read_only: bool = False
    last_synced_at: datetime | None = None


class CalendarListOut(CamelModel):
    items: list[CalendarOut]


class CalendarCreate(CamelModel):
    name: str
    tone: str = "nominal"
    caldav_url: str | None = None
    caldav_username: str | None = None
    caldav_password: str | None = None
    read_only: bool = False


class CalendarUpdate(CamelModel):
    """A partial update — ``null`` leaves a field alone. A ``caldav_*`` field set to the
    empty string clears it, which is how a calendar is unbound from its server."""

    name: str | None = None
    tone: str | None = None
    caldav_url: str | None = None
    caldav_username: str | None = None
    caldav_password: str | None = None
    read_only: bool | None = None


class EventOut(CamelModel):
    """One stored event — the rule, not its occurrences."""

    id: str
    calendar_id: str
    uid: str
    title: str
    start: datetime
    end: datetime
    timezone: str
    all_day: bool
    description: str | None = None
    location: str | None = None
    rrule: str | None = None
    exdates: list[str] = []
    #: The dates of the series that were changed on their own, by original start.
    changed_dates: list[datetime] = []


class EventListOut(CamelModel):
    items: list[EventOut]


class OccurrenceOut(CamelModel):
    """One dated instance — what a calendar grid renders. ``originalStart`` addresses this
    instance of a series, to change or cancel exactly it, and ``changed`` says that it was
    changed on its own; ``rrule`` is still the series'."""

    occurrence_id: str
    event_id: str
    calendar_id: str
    title: str
    start: datetime
    end: datetime
    timezone: str
    all_day: bool
    recurring: bool
    description: str | None = None
    location: str | None = None
    rrule: str | None = None
    original_start: datetime
    changed: bool


class OccurrenceListOut(CamelModel):
    items: list[OccurrenceOut]


class OccurrenceUpdate(CamelModel):
    """The changed fields of one date; ``null`` leaves a field alone, and an empty
    ``description`` or ``location`` clears it."""

    title: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    timezone: str | None = None
    all_day: bool | None = None
    description: str | None = None
    location: str | None = None


class EventCreate(CamelModel):
    calendar_id: str
    title: str
    start: datetime
    end: datetime | None = None
    timezone: str = DEFAULT_TIMEZONE
    all_day: bool = False
    description: str | None = None
    location: str | None = None
    rrule: str | None = None


class EventUpdate(CamelModel):
    calendar_id: str | None = None
    title: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    timezone: str | None = None
    all_day: bool | None = None
    description: str | None = None
    location: str | None = None
    rrule: str | None = None
    # Explicit, because ``rrule: null`` already means "leave it alone" in a partial patch —
    # this is the only way to turn a series back into a single event.
    clear_rrule: bool = False
    # The dates changed on their own, by original start, that may go when the new schedule has
    # no place for them.
    drop_changed_dates: list[datetime] = []


class LostDateOut(CamelModel):
    """A date changed on its own that an edit would lose, and where it shows now."""

    original_start: datetime
    start: datetime
    all_day: bool


class ChangedDatesLostOut(CamelModel):
    """The body of the 428 for an edit of a series that would lose changed dates."""

    detail: str
    changed_dates: list[LostDateOut]


class SyncOut(CamelModel):
    pulled_created: int
    pulled_updated: int
    pushed: int
    removed_locally: int
    skipped: int
    last_synced_at: datetime | None = None


class SyncFailureOut(CamelModel):
    """A calendar that couldn't be synced. ``reason`` holds no credential."""

    id: str
    name: str
    reason: str


class SyncAllOut(CamelModel):
    """The result of reconciling every remote-bound calendar at once.

    ``calendars`` is how many were bound to a server (0 ⇒ there was nothing to sync, which
    is a different thing to say than "no changes"), ``changed`` the total number of events
    that moved in either direction, and ``failed`` the calendars that didn't sync and why.
    """

    calendars: int
    changed: int
    failed: list[SyncFailureOut] = []


class ImportOut(CamelModel):
    created: int
    updated: int
    skipped: int


class ParseIn(CamelModel):
    phrase: str
    timezone: str = DEFAULT_TIMEZONE


class DraftOut(CamelModel):
    """A parsed phrase, *not* a stored event — the operator confirms it before it lands."""

    title: str
    start: datetime
    end: datetime
    timezone: str
    all_day: bool
    description: str | None = None
    location: str | None = None
    rrule: str | None = None


# --- calendars ------------------------------------------------------------


@router.get("/calendars", response_model=CalendarListOut)
async def list_calendars(request: Request) -> CalendarListOut:
    service = deps.calendar(request)
    rows = await service.list_calendars(OPERATOR_ID)
    return CalendarListOut(items=[_calendar_out(row) for row in rows])


@router.post("/calendars", status_code=201, response_model=CalendarOut)
async def create_calendar(body: CalendarCreate, request: Request) -> CalendarOut:
    service = deps.calendar(request)
    with _mapped():
        created = await service.create_calendar(
            OPERATOR_ID,
            body.name,
            tone=body.tone,
            caldav_url=body.caldav_url,
            caldav_username=body.caldav_username,
            caldav_password=body.caldav_password,
            read_only=body.read_only,
        )
    return _calendar_out(created)


@router.patch("/calendars/{calendar_id}", response_model=CalendarOut)
async def update_calendar(calendar_id: str, body: CalendarUpdate, request: Request) -> CalendarOut:
    service = deps.calendar(request)

    async def work() -> CalendarView:
        return await service.update_calendar(
            OPERATOR_ID,
            calendar_id,
            name=body.name,
            tone=body.tone,
            caldav_url=body.caldav_url,
            caldav_username=body.caldav_username,
            caldav_password=body.caldav_password,
            read_only=body.read_only,
        )

    with _mapped():
        return _calendar_out(await service.writes.run([calendar_id], work))


@router.delete("/calendars/{calendar_id}", status_code=204)
async def delete_calendar(calendar_id: str, request: Request) -> Response:
    service = deps.calendar(request)
    with _mapped():
        await service.writes.run(
            [calendar_id], lambda: service.delete_calendar(OPERATOR_ID, calendar_id)
        )
    return Response(status_code=204)


async def _sync(syncer: CalDavSync, calendar_id: str) -> SyncResult | str:
    """Sync one calendar, or say why its server couldn't be used."""
    try:
        return await syncer.sync(OPERATOR_ID, calendar_id)
    except (DavError, SSRFError) as exc:
        # No traceback: it can quote the server's URL as saved, password included.
        reason = failure_reason(exc)
        logger.warning("calendar sync failed for %s: %s", calendar_id, reason)
        return reason
    except Exception as exc:
        logger.warning("calendar sync failed for %s", calendar_id, exc_info=True)
        return failure_reason(exc)


@router.post("/calendars/{calendar_id}/sync", response_model=SyncOut)
async def sync_calendar(calendar_id: str, request: Request) -> SyncOut:
    """Reconcile a calendar with its CalDAV server (`CAL-2`).

    A refused server URL is a **502**, not a 422: the request was well-formed and the
    calendar's binding is what the operator has to fix, so it reads as an upstream problem
    rather than a bad call.
    """
    service = deps.calendar(request)
    if not (await service.get_calendar(OPERATOR_ID, calendar_id)).synced:
        raise HTTPException(status_code=422, detail="This calendar isn't linked to a server.")
    result = await _sync(CalDavSync(service), calendar_id)
    if isinstance(result, str):
        raise HTTPException(status_code=502, detail=result)

    calendar = await service.get_calendar(OPERATOR_ID, calendar_id)
    return SyncOut(
        pulled_created=result.pulled_created,
        pulled_updated=result.pulled_updated,
        pushed=result.pushed,
        removed_locally=result.removed_locally,
        skipped=result.skipped,
        last_synced_at=calendar.last_synced_at,
    )


@router.post("/sync", response_model=SyncAllOut)
async def sync_all_calendars(request: Request) -> SyncAllOut:
    """Reconcile every calendar bound to a CalDAV server (`CAL-2`).

    Which calendars are remote, and what "one sync" means across them, is decided here
    rather than by the caller looping over `/calendars/{id}/sync` — the surface that shows
    a SYNC button should be able to press it with one call and render what came back.

    One server being unreachable doesn't abandon the others: the failure is collected and
    the remaining calendars still sync, so a single stale binding can't silently stop the
    rest of the schedule from updating.
    """
    service = deps.calendar(request)
    syncer = CalDavSync(service)
    remote = [row for row in await service.list_calendars(OPERATOR_ID) if row.synced]

    changed = 0
    failed: list[SyncFailureOut] = []
    for calendar in remote:
        result = await _sync(syncer, calendar.id)
        if isinstance(result, str):
            failed.append(SyncFailureOut(id=calendar.id, name=calendar.name, reason=result))
            continue
        changed += (
            result.pulled_created + result.pulled_updated + result.pushed + result.removed_locally
        )
    return SyncAllOut(calendars=len(remote), changed=changed, failed=failed)


# --- ICS files (`CAL-2`) --------------------------------------------------


@router.get("/calendars/{calendar_id}/export")
async def export_ics_file(calendar_id: str, request: Request) -> Response:
    service = deps.calendar(request)
    with _mapped():
        document = await export_calendar(service, OPERATOR_ID, calendar_id)
    return Response(
        content=document,
        media_type=ICS_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{calendar_id}.ics"'},
    )


@router.post("/calendars/{calendar_id}/import", response_model=ImportOut)
async def import_ics_file(calendar_id: str, request: Request, file: UploadFile) -> ImportOut:
    raw = await file.read()
    if len(raw) > _MAX_ICS_BYTES:
        raise HTTPException(status_code=413, detail="That calendar file is too large.")
    service = deps.calendar(request)
    with _mapped():
        result = await service.writes.run(
            [calendar_id], lambda: import_into(service, OPERATOR_ID, calendar_id, raw)
        )
    return ImportOut(created=result.created, updated=result.updated, skipped=result.skipped)


# --- events ---------------------------------------------------------------


@router.get("/events", response_model=EventListOut)
async def list_events(
    request: Request,
    calendar_id: Annotated[str | None, Query(alias="calendarId")] = None,
) -> EventListOut:
    """The stored events — a recurring series appears once. For the dated instances a
    grid renders, call ``/calendar/occurrences``."""
    service = deps.calendar(request)
    rows = await service.list_events(OPERATOR_ID, calendar_id)
    return EventListOut(items=[_event_out(row) for row in rows])


@router.get("/occurrences", response_model=OccurrenceListOut)
async def list_occurrences(
    request: Request,
    start: Annotated[datetime | None, Query()] = None,
    end: Annotated[datetime | None, Query()] = None,
    calendar_id: Annotated[str | None, Query(alias="calendarId")] = None,
) -> OccurrenceListOut:
    """Everything between two moments, recurrences expanded. Defaults to a month either
    side of now; an over-wide window is refused rather than silently truncated, so a caller
    is never quietly shown less than it asked for."""
    now = datetime.now(UTC)
    window_start = start or (now - _DEFAULT_WINDOW)
    window_end = end or (now + _DEFAULT_WINDOW)
    if window_end < window_start:
        raise HTTPException(status_code=422, detail="The end can't be before the start.")
    if window_end - window_start > _MAX_WINDOW:
        raise HTTPException(
            status_code=422, detail=f"Pick a range of {_MAX_WINDOW.days} days or fewer."
        )

    service = deps.calendar(request)
    with _mapped():
        found = await service.occurrences(
            OPERATOR_ID,
            window_start,
            window_end,
            calendar_ids=[calendar_id] if calendar_id else None,
        )
    return OccurrenceListOut(items=[_occurrence_out(row) for row in found])


@router.post("/events", status_code=201, response_model=EventOut)
async def create_event(body: EventCreate, request: Request) -> EventOut:
    service = deps.calendar(request)
    with _mapped():
        created = await service.create_event(
            OPERATOR_ID,
            body.calendar_id,
            title=body.title,
            starts_at=body.start,
            ends_at=body.end,
            timezone=body.timezone,
            all_day=body.all_day,
            description=body.description,
            location=body.location,
            rrule=body.rrule,
        )
    return _event_out(created)


@router.get("/events/{event_id}", response_model=EventOut)
async def get_event(event_id: str, request: Request) -> EventOut:
    service = deps.calendar(request)
    with _mapped():
        return _event_out(await service.get_event(OPERATOR_ID, event_id))


@router.patch(
    "/events/{event_id}",
    response_model=EventOut,
    responses={428: {"model": ChangedDatesLostOut}},
)
async def update_event(
    event_id: str, body: EventUpdate, request: Request
) -> EventOut | JSONResponse:
    """Edit an event, or move it to another calendar, here and on its calendar's server. A
    server that can't do it is a 502, whose detail says what was saved. A new schedule with no
    place for some of the dates changed on their own is a 428 with all of them, and nothing is
    saved, unless ``dropChangedDates`` names each."""
    syncer = CalDavSync(deps.calendar(request))
    with _mapped():
        try:
            updated = await syncer.update_event(
                OPERATOR_ID,
                event_id,
                calendar_id=body.calendar_id,
                title=body.title,
                starts_at=body.start,
                ends_at=body.end,
                timezone=body.timezone,
                all_day=body.all_day,
                description=body.description,
                location=body.location,
                rrule=body.rrule,
                clear_rrule=body.clear_rrule,
                drop_changed_dates=[calendar_instant(at) for at in body.drop_changed_dates],
            )
        except ChangedDatesLost as exc:
            refusal = ChangedDatesLostOut(
                detail=str(exc),
                changed_dates=[
                    LostDateOut(
                        original_start=each.original_start,
                        start=each.starts_at,
                        all_day=each.all_day,
                    )
                    for each in exc.dates
                ],
            )
            return JSONResponse(refusal.model_dump(mode="json", by_alias=True), status_code=428)
    return _event_out(updated)


@router.delete("/events/{event_id}", status_code=204)
async def delete_event(event_id: str, request: Request) -> Response:
    """Delete the event, the whole series when it recurs, here and on its calendar's server.
    A server that can't do it is a 502, and the event stays."""
    with _mapped():
        await CalDavSync(deps.calendar(request)).delete_event(OPERATOR_ID, event_id)
    return Response(status_code=204)


@router.patch("/events/{event_id}/occurrences", response_model=OccurrenceOut)
async def change_occurrence(
    event_id: str,
    body: OccurrenceUpdate,
    request: Request,
    original_start: Annotated[datetime, Query(alias="originalStart")],
) -> OccurrenceOut:
    """Change one instance of a series, here and on its calendar's server. It stays part of the
    series, and changing it again changes it further. A server that can't do it is a 502, whose
    detail says so when it isn't known whether the change was made."""
    syncer = CalDavSync(deps.calendar(request))
    with _mapped():
        changed = await syncer.change_occurrence(
            OPERATOR_ID,
            event_id,
            original_start,
            title=body.title,
            starts_at=body.start,
            ends_at=body.end,
            timezone=body.timezone,
            all_day=body.all_day,
            description=body.description,
            location=body.location,
        )
    return _occurrence_out(changed)


@router.delete("/events/{event_id}/occurrences", response_model=EventOut)
async def cancel_occurrence(
    event_id: str,
    request: Request,
    original_start: Annotated[datetime | None, Query(alias="originalStart")] = None,
    start: Annotated[datetime | None, Query()] = None,
) -> EventOut:
    """Cancel one instance of a series, here and on its calendar's server, leaving the rule
    intact. ``start`` names it by where it shows, which is refused where two dates do. A server
    that can't do it is a 502, and the occurrence stays."""
    named = original_start or start
    if named is None:
        raise HTTPException(status_code=422, detail="Say which date to delete.")
    syncer = CalDavSync(deps.calendar(request))
    with _mapped():
        return _event_out(
            await syncer.cancel_occurrence(
                OPERATOR_ID, event_id, named, shown=original_start is None
            )
        )


# --- natural language (`CAL-3`) -------------------------------------------


@router.post("/parse", response_model=DraftOut)
async def parse_phrase(body: ParseIn, request: Request) -> DraftOut:
    """Parse a phrase into a **draft** the caller then confirms — this writes nothing."""
    parser = deps.calendar(request).nl
    if parser is None:
        raise HTTPException(status_code=503, detail="Natural-language entry is unavailable.")
    try:
        draft = await parser.parse(body.phrase, timezone=body.timezone)
    except DegradedCapabilityError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _draft_out(draft)


# --- plumbing -------------------------------------------------------------


@contextmanager
def _mapped() -> Generator[None]:
    """Map malformed input (a bad zone, an unparseable rule, an empty title) to a 422, a
    calendar that a sync or another change holds to a 409, and a calendar server that failed or
    refused to a 502. An unknown id is a 404 already (`core/http_errors.py`)."""
    try:
        yield
    except CalendarBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (DavError, SSRFError) as exc:
        raise HTTPException(status_code=502, detail=failure_reason(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _calendar_out(view: CalendarView) -> CalendarOut:
    return CalendarOut(
        id=view.id,
        name=view.name,
        tone=view.tone,
        synced=view.synced,
        sync_url=view.sync_url,
        read_only=view.read_only,
        last_synced_at=view.last_synced_at,
    )


def _event_out(view: EventView) -> EventOut:
    shown = lone_date(view) or view
    return EventOut(
        id=view.id,
        calendar_id=view.calendar_id,
        uid=view.uid,
        title=shown.title,
        start=shown.starts_at,
        end=shown.ends_at,
        timezone=shown.timezone,
        all_day=shown.all_day,
        description=shown.description,
        location=shown.location,
        rrule=view.rrule,
        exdates=view.exdates,
        changed_dates=[] if shown is not view else changed_dates(view),
    )


def _occurrence_out(view: OccurrenceView) -> OccurrenceOut:
    return OccurrenceOut(
        occurrence_id=view.occurrence_id,
        event_id=view.event_id,
        calendar_id=view.calendar_id,
        title=view.title,
        start=view.starts_at,
        end=view.ends_at,
        timezone=view.timezone,
        all_day=view.all_day,
        recurring=view.recurring,
        description=view.description,
        location=view.location,
        rrule=view.rrule,
        original_start=view.original_start,
        changed=view.changed,
    )


def _draft_out(draft: EventDraft) -> DraftOut:
    return DraftOut(
        title=draft.title,
        start=draft.starts_at,
        end=draft.ends_at,
        timezone=draft.timezone,
        all_day=draft.all_day,
        description=draft.description,
        location=draft.location,
        rrule=draft.rrule,
    )
