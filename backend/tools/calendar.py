"""Calendar tools — the agent's thin adapter over the calendar capability (`CAL-1..3`).

Thin pass-throughs to :class:`~services.calendar.CalendarService` reached via ``RunDeps``;
every rule about zones, recurrence expansion, and validation lives in the service, which is
the same one the REST routes call. Writes are exits (``services/exits.py``): an event can
reach other people through a synced calendar.

If the calendar isn't wired into the run, each tool fails as unavailable.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, tzinfo

from pydantic_ai import FunctionToolset, ModelRetry, RunContext, ToolFailed
from pydantic_ai.exceptions import ApprovalRequired

from core.diagnostics import render_tool_error
from core.exceptions import NotFoundError, SSRFError
from core.text import clip
from core.untrusted import new_nonce, untrusted_fence, untrusted_preamble, wrap_untrusted
from models.calendar import DEFAULT_TIMEZONE
from services.calendar import CalendarService, EventView, OccurrenceView
from services.calendar.caldav import CalDavSync
from services.calendar.dav import DavError, OutcomeUnknown
from services.calendar.occurrences import occurrence_at, original_start_of
from services.calendar.recurrence import parse_zone
from services.calendar.remote import failure_reason
from services.calendar.schedule import Timed
from services.permissions import asks

from .deps import RunDeps
from .failures import failed, unavailable

_UNAVAILABLE = "the calendar is unavailable in this run"
# How far ahead `agenda` looks when the caller names no end — a fortnight answers "what's
# coming up" without expanding a decade of a daily rule.
_DEFAULT_AGENDA_DAYS = 14
_MAX_AGENDA_DAYS = 366
_TITLE_CHARS = 80
_GUESTS_TOLD = "If other people are invited, the server may tell them."


def calendar_toolset() -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool
    async def agenda(
        ctx: RunContext[RunDeps], start: str | None = None, end: str | None = None
    ) -> dict[str, object]:
        """Lists events across the operator's calendars between `start` and `end`, each
        occurrence of a recurring event separately, plus the calendars themselves and
        which are read-only. Check it before scheduling to avoid clashes.

        Each event carries `event_id`, its `occurrence_start` and `occurrence_end`,
        `event` (its title and location, as whoever wrote the event put them), `all_day`,
        `recurring` and `calendar_id`. `range` is the window searched. A window can span
        at most 366 days; page through anything longer.

        Args:
            start: An ISO 8601 timestamp. Default now. Include the operator's UTC offset
                (`2026-06-12T09:00:00+02:00`), because a timestamp without one is read as
                UTC.
            end: An ISO 8601 timestamp, with its offset. Default two weeks after `start`.
        """
        service = ctx.deps.caps.get_optional(CalendarService)
        if service is None:
            raise unavailable(_UNAVAILABLE)
        window_start = _moment(start) if start else datetime.now(UTC)
        window_end = _moment(end) if end else window_start + timedelta(days=_DEFAULT_AGENDA_DAYS)
        if window_end < window_start:
            raise ModelRetry(render_tool_error("`end` is before `start`"))
        if window_end - window_start > timedelta(days=_MAX_AGENDA_DAYS):
            raise ModelRetry(
                render_tool_error(
                    f"the window is longer than {_MAX_AGENDA_DAYS} days",
                    hints=["ask for a shorter window and page through the rest"],
                )
            )
        found = await service.occurrences(ctx.deps.owner_id, window_start, window_end)
        calendars = await service.list_calendars(ctx.deps.owner_id)
        # An invitation's title and place are the sender's words: one preamble for
        # the batch, one fence per event sharing its nonce.
        nonce = new_nonce()
        return {
            "range": {"start": window_start.isoformat(), "end": window_end.isoformat()},
            "instruction": untrusted_preamble(nonce),
            "events": [_occurrence(occurrence, nonce) for occurrence in found],
            "calendars": [
                {"calendar_id": row.id, "name": row.name, "read_only": row.read_only}
                for row in calendars
            ],
        }

    @toolset.tool(args_validator=_name_the_change)
    async def save(
        ctx: RunContext[RunDeps],
        title: str | None = None,
        start: str | None = None,
        end: str | None = None,
        event_id: str | None = None,
        occurrence_start: str | None = None,
        calendar_id: str | None = None,
        timezone: str | None = None,
        all_day: bool = False,
        location: str | None = None,
        description: str | None = None,
        rrule: str | None = None,
    ) -> dict[str, object]:
        """Creates an event, or updates one when `event_id` is given (the whole series, or
        one occurrence with `occurrence_start`). Returns the event as stored, with its
        `event_id`.

        An event is an entry on the operator's calendar; something the platform itself
        should do on a schedule, such as sending a reminder or running a check, is a
        routine, drafted in `~/drafts/routines`.

        Resolve relative dates ("next Tuesday") against today's date in the operator's
        zone, and state the date and time you chose in your reply so a misreading shows.
        On an update, only the fields you pass change.

        Args:
            title: The event's name, as the operator would write it. Required for a new
                event.
            start: An ISO 8601 timestamp with its UTC offset, because one without is read
                as UTC. For an all-day event, a bare date (`2026-06-12`). Required for a
                new event.
            end: An ISO 8601 timestamp with its offset. Omit for a one-hour event, or a
                one-day all-day event. An all-day `end` is the day after the last day.
            event_id: The event to update, from `calendar_agenda`.
            occurrence_start: With `event_id`, the `occurrence_start` of the one instance
                of a series to change; the rest of the series stays.
            calendar_id: The calendar for a new event, from `calendar_agenda`. Omit for
                the operator's first writable calendar.
            timezone: The IANA zone the event belongs to (`Europe/Madrid`). Default the
                operator's own zone. It keeps a repeating event at the same local time
                across daylight-saving changes.
            all_day: True for a new event with no time of day.
            rrule: An RFC 5545 rule for a repeating event, such as
                `FREQ=WEEKLY;BYDAY=MO`. On an update, it replaces the series' recurrence.
        """
        service = ctx.deps.caps.get_optional(CalendarService)
        if service is None:
            raise unavailable(_UNAVAILABLE)
        if event_id is not None and occurrence_start is not None:
            if rrule is not None:
                raise ModelRetry(
                    render_tool_error(
                        "one date of a series can't repeat by a rule of its own",
                        hints=["leave out `rrule`, or `occurrence_start` to change the series"],
                    )
                )
            return await _change_occurrence(
                ctx,
                service,
                event_id,
                occurrence_start,
                title=title,
                start=start,
                end=end,
                timezone=timezone,
                location=location,
                description=description,
            )
        if event_id is not None:
            return await _update(
                ctx,
                service,
                event_id,
                title=title,
                start=start,
                end=end,
                timezone=timezone,
                location=location,
                description=description,
                rrule=rrule,
            )
        if title is None or start is None:
            raise ModelRetry(
                render_tool_error(
                    "a new event needs `title` and `start`",
                    hints=["to change an existing event, pass its `event_id`"],
                )
            )
        target = calendar_id or await _default_calendar(ctx)
        if target is None:
            raise ModelRetry(
                render_tool_error(
                    "the operator has no writable calendar",
                    hints=["ask the operator to add one"],
                )
            )
        try:
            created = await service.create_event(
                ctx.deps.owner_id,
                target,
                title=title,
                starts_at=_moment(start),
                ends_at=_moment(end) if end else None,
                timezone=timezone or DEFAULT_TIMEZONE,
                all_day=all_day,
                location=location,
                description=description,
                rrule=rrule,
            )
        except NotFoundError as exc:
            raise ModelRetry(
                render_tool_error(
                    "no such calendar",
                    cause=str(exc),
                    hints=["take a `calendar_id` from `calendar_agenda`"],
                )
            ) from exc
        except ValueError as exc:
            raise ModelRetry(
                render_tool_error("the event could not be created", cause=str(exc))
            ) from exc
        return _event(created)

    @toolset.tool(args_validator=_name_the_deletion)
    async def delete(
        ctx: RunContext[RunDeps], event_id: str, occurrence_start: str | None = None
    ) -> str:
        """Deletes an event, or one occurrence of a recurring event with
        `occurrence_start`.

        Without `occurrence_start` the whole event goes, every occurrence of a series
        included, so pass it whenever the operator means a single date.

        Args:
            event_id: The `event_id` from `calendar_agenda`.
            occurrence_start: The `occurrence_start` of the one instance to cancel, as
                `calendar_agenda` gave it. The rest of the series stays.
        """
        service = ctx.deps.caps.get_optional(CalendarService)
        if service is None:
            raise unavailable(_UNAVAILABLE)
        syncer = CalDavSync(service)
        try:
            if occurrence_start:
                _ = await syncer.cancel_occurrence(
                    ctx.deps.owner_id, event_id, _moment(occurrence_start), shown=True
                )
                return "Cancelled that occurrence; the rest of the series is unchanged."
            await syncer.delete_event(ctx.deps.owner_id, event_id)
        except NotFoundError as exc:
            raise _no_such_event(exc) from exc
        except (DavError, SSRFError) as exc:
            raise _server_failed("the deletion did not go through", exc) from exc
        except ValueError as exc:
            raise ModelRetry(
                render_tool_error("the deletion could not be applied", cause=str(exc))
            ) from exc
        return "Deleted."

    return toolset


async def _update(
    ctx: RunContext[RunDeps],
    service: CalendarService,
    event_id: str,
    *,
    title: str | None,
    start: str | None,
    end: str | None,
    timezone: str | None,
    location: str | None,
    description: str | None,
    rrule: str | None,
) -> dict[str, object]:
    try:
        updated = await CalDavSync(service).update_event(
            ctx.deps.owner_id,
            event_id,
            title=title,
            starts_at=_moment(start) if start else None,
            ends_at=_moment(end) if end else None,
            timezone=timezone,
            location=location,
            description=description,
            rrule=rrule,
        )
    except NotFoundError as exc:
        raise _no_such_event(exc) from exc
    except (DavError, SSRFError) as exc:
        raise _server_failed("the event was not changed", exc) from exc
    except ValueError as exc:
        raise ModelRetry(
            render_tool_error("the change could not be applied", cause=str(exc))
        ) from exc
    return _event(updated)


async def _change_occurrence(
    ctx: RunContext[RunDeps],
    service: CalendarService,
    event_id: str,
    occurrence_start: str,
    *,
    title: str | None,
    start: str | None,
    end: str | None,
    timezone: str | None,
    location: str | None,
    description: str | None,
) -> dict[str, object]:
    try:
        changed = await CalDavSync(service).change_occurrence(
            ctx.deps.owner_id,
            event_id,
            _moment(occurrence_start),
            shown=True,
            title=title,
            starts_at=_moment(start) if start else None,
            ends_at=_moment(end) if end else None,
            timezone=timezone,
            location=location,
            description=description,
        )
    except NotFoundError as exc:
        raise _no_such_event(exc) from exc
    except (DavError, SSRFError) as exc:
        raise _server_failed("the occurrence was not changed", exc) from exc
    except ValueError as exc:
        raise ModelRetry(
            render_tool_error("the occurrence could not be changed", cause=str(exc))
        ) from exc
    return _changed_date(changed)


def _server_failed(what: str, exc: DavError | SSRFError) -> ToolFailed:
    if isinstance(exc, OutcomeUnknown):
        what = "it isn't known whether the calendar's server made the change"
    return failed(what, cause=failure_reason(exc))


def _no_such_event(exc: NotFoundError) -> ModelRetry:
    return ModelRetry(
        render_tool_error(
            "no such event",
            cause=str(exc),
            hints=["take an `event_id` from `calendar_agenda`"],
        )
    )


async def _name_the_deletion(
    ctx: RunContext[RunDeps], event_id: str, occurrence_start: str | None = None
) -> None:
    """At a level that asks, name the event on the operator's card; a missing event fails here.

    Runs as argument validation because the reach gate's deferral still passes through it.
    """
    if ctx.tool_call_approved or not asks(ctx.deps.permission, ctx.tool_name or ""):
        return
    service = ctx.deps.caps.get_optional(CalendarService)
    if service is None:
        raise unavailable(_UNAVAILABLE)
    try:
        event = await service.get_event(ctx.deps.owner_id, event_id)
        calendar = await service.get_calendar(ctx.deps.owner_id, event.calendar_id)
    except NotFoundError as exc:
        raise _no_such_event(exc) from exc
    line = _deletion_line(event, _moment(occurrence_start) if occurrence_start else None)
    if calendar.synced and event.may_be_on_server:
        line += f" The copy on the calendar's server goes too. {_GUESTS_TOLD}"
    raise ApprovalRequired(metadata={"explanation": line})


async def _name_the_change(
    ctx: RunContext[RunDeps],
    title: str | None = None,
    start: str | None = None,
    end: str | None = None,
    event_id: str | None = None,
    occurrence_start: str | None = None,
    calendar_id: str | None = None,
    timezone: str | None = None,
    all_day: bool = False,
    location: str | None = None,
    description: str | None = None,
    rrule: str | None = None,
) -> None:
    """At a level that asks, say on the operator's card that changing a synced event changes its
    server's copy. Any other save asks with the level's own words."""
    _ = title, start, end, calendar_id, timezone, all_day, location, description, rrule
    if ctx.tool_call_approved or not asks(ctx.deps.permission, ctx.tool_name or ""):
        return
    service = ctx.deps.caps.get_optional(CalendarService)
    if service is None or event_id is None:
        return
    try:
        event = await service.get_event(ctx.deps.owner_id, event_id)
        calendar = await service.get_calendar(ctx.deps.owner_id, event.calendar_id)
    except NotFoundError as exc:
        raise _no_such_event(exc) from exc
    if not calendar.synced or not event.may_be_on_server:
        return
    if occurrence_start is None:
        whole = "every occurrence of " if event.rrule else ""
        line = f"Changes {whole}{_quoted(event.title)}, on the calendar's server too."
    else:
        date = _date_at(event, _moment(occurrence_start))
        line = (
            f"Changes only the {_when(date)} occurrence of {_quoted(date.title)}, on the "
            + "calendar's server too; the rest of the series stays."
        )
    raise ApprovalRequired(metadata={"explanation": f"{line} {_GUESTS_TOLD}"})


def _date_at(event: EventView, shown_at: datetime) -> OccurrenceView | EventView:
    """The one date of a series that shows at a moment. Where none does, the call goes on to
    fail, and its card names the moment it was given."""
    try:
        return occurrence_at(event, original_start_of(event, shown_at))
    except ValueError:
        length = event.ends_at - event.starts_at
        return replace(event, starts_at=shown_at, ends_at=shown_at + length)


def _quoted(title: str) -> str:
    """A title on one line in quotes, so it reads as the event's words, not the card's."""
    return f"“{clip(' '.join(title.split()), _TITLE_CHARS)}”"


def _deletion_line(event: EventView, occurrence: datetime | None) -> str:
    """One sentence naming the event a delete removes."""
    if occurrence is not None:
        date = _date_at(event, occurrence)
        named = f"{_when(date)} occurrence of {_quoted(date.title)}"
        return f"Cancels the {named}; the rest of the series stays."
    title, when = _quoted(event.title), _when(event)
    if event.rrule:
        return f"Deletes every occurrence of {title}, a series starting {when}."
    return f"Deletes {title}, {when}."


def _when(date: Timed) -> str:
    if date.all_day:
        day = date.starts_at.astimezone(UTC)
        return f"{day:%a} {day.day} {day:%b %Y}, all day"
    zone: tzinfo
    try:
        zone = parse_zone(date.timezone)
    except ValueError:
        zone = UTC
    local_start, local_end = date.starts_at.astimezone(zone), date.ends_at.astimezone(zone)
    day = f"{local_start:%a} {local_start.day} {local_start:%b %Y}"
    if local_end.date() == local_start.date():
        span = f"{local_start:%H:%M}–{local_end:%H:%M}"
    else:
        span = f"{local_start:%H:%M} to {local_end:%a} {local_end.day} {local_end:%b %H:%M}"
    return f"{day} {span} ({zone})"


async def _default_calendar(ctx: RunContext[RunDeps]) -> str | None:
    """The calendar a new event lands on when the model named none — the operator's first
    writable one. Chosen here rather than in the service: "where does this go by default"
    is a convenience for the *agent*, not a rule of the capability."""
    service = ctx.deps.caps.get_optional(CalendarService)
    assert service is not None
    calendars = await service.list_calendars(ctx.deps.owner_id)
    writable = next((row for row in calendars if not row.read_only), None)
    return writable.id if writable is not None else None


def _moment(raw: str) -> datetime:
    """Parse an ISO-8601 timestamp the model produced. A bad one is a ``ModelRetry`` — the
    model can fix its own formatting, which is exactly what that signal is for."""
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError) as exc:
        raise ModelRetry(
            render_tool_error(
                f"{raw!r} is not an ISO 8601 timestamp",
                hints=["write it like `2026-06-12T13:00:00+02:00`, with the offset"],
            )
        ) from exc
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _occurrence(view: OccurrenceView, nonce: str) -> dict[str, object]:
    written = f"title: {view.title}\nlocation: {view.location or ''}"
    # Tells a date that was moved from another of its series at the same time.
    original = {"original_start": view.original_start.isoformat()} if view.changed else {}
    return {
        "event_id": view.event_id,
        "occurrence_start": view.starts_at.isoformat(),
        "occurrence_end": view.ends_at.isoformat(),
        "event": untrusted_fence(written, nonce, source="calendar event"),
        "all_day": view.all_day,
        "recurring": view.recurring,
        "calendar_id": view.calendar_id,
        **original,
    }


def _changed_date(view: OccurrenceView) -> dict[str, object]:
    return {
        "event_id": view.event_id,
        "occurrence_start": view.starts_at.isoformat(),
        "calendar_id": view.calendar_id,
        "title": wrap_untrusted(view.title, source="calendar event title"),
        "start": view.starts_at.isoformat(),
        "end": view.ends_at.isoformat(),
        "timezone": view.timezone,
        "all_day": view.all_day,
    }


def _event(view: EventView) -> dict[str, object]:
    return {
        "event_id": view.id,
        "calendar_id": view.calendar_id,
        # An invitation's title is its sender's, even after the operator edits the event.
        "title": wrap_untrusted(view.title, source="calendar event title"),
        "start": view.starts_at.isoformat(),
        "end": view.ends_at.isoformat(),
        "timezone": view.timezone,
        "all_day": view.all_day,
        "rrule": view.rrule,
    }
