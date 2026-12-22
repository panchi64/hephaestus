"""The calendar capability (`CAL-1`) — calendars, events, and the expanded read.

CRUD over an at-rest-sealed store, plus the one read that matters: **what is on the
calendar between two instants**. That read is where recurrence lives — a stored ``RRULE``
is expanded on the way out (`occurrences.py`), never on the way in, so a series is one row
and an open-ended rule is bounded by the window the caller asked for.

The invariants the store keeps:

- **An event is normalized before it is stored.** An all-day event is floored to UTC
  midnights with an exclusive end, a timed event's zone is validated, and a recurrence rule
  is parsed once at write time — so a rule that can never expand is rejected at the point
  the operator can fix it, not on some later read.
- **A single occurrence is cancelled, never deleted.** Removing one instance of a series
  appends an ``EXDATE``; the rule itself is untouched, which is what keeps "delete this
  one" and "delete the series" genuinely different operations.
- **A date changed on its own stays in its series** (`overrides.py`), and an edit of the series
  that has no place for it is refused rather than losing it silently.
- **Content comes back decrypted; structure never needed decrypting.** Listing a window
  ranges over clear ``starts_at``/``ends_at`` columns and only opens the vault for the
  events that survive the range — so a year-wide calendar costs no decryption for the
  eleven months nobody asked about.

Raises domain errors (`NotFoundError`) and :class:`ValueError` for malformed input only —
the route maps both to HTTP.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Unpack

from sqlalchemy import ColumnElement, Engine, and_, or_
from sqlmodel import Session, col, select

from core.db import in_session
from core.exceptions import NotFoundError
from core.serde import as_utc
from core.vault import Vault
from models.calendar import (
    DEFAULT_TIMEZONE,
    LEFT_BEHIND,
    Calendar,
    CalendarEvent,
    CalendarOverride,
    new_uid,
)
from services.calendar.cancellations import (
    Series,
    carry_cancellations,
    carry_until,
    merge_server_cancellations,
)
from services.calendar.exclusive import ExclusiveWrites
from services.calendar.occurrences import next_of, occurrences_of
from services.calendar.override_rows import OverrideRows
from services.calendar.overrides import carry_overrides, in_order
from services.calendar.recurrence import cancelled_instants, following_start, parse_zone
from services.calendar.schedule import normalize_span, series_of, validated_rrule
from services.calendar.views import (
    CalendarView,
    EventEdit,
    EventView,
    OccurrenceView,
    Override,
    ServerCopy,
)

if TYPE_CHECKING:
    # Only ever an annotation here — the store never parses anything, it just carries the
    # parser for its callers (see `CalendarService.nl`), so importing it lazily keeps the
    # store's import free of the model layer.
    from services.calendar.nl import CalendarNaturalLanguage

# How far a "what's next" lookahead searches before giving up (see `upcoming`).
_UPCOMING_HORIZON_DAYS = 366


class CalendarService:
    def __init__(
        self,
        engine: Engine,
        vault: Vault,
        *,
        nl: CalendarNaturalLanguage | None = None,
    ) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault
        self._overrides: OverrideRows = OverrideRows(vault)
        # Natural-language event entry (`CAL-3`). It hangs off the service rather than
        # standing beside it because the calendar reaches its callers as ONE capability
        # handle — a tool that has the calendar has everything the calendar can do. The
        # service itself never calls it: parsing needs a model resolver, storing doesn't.
        # None ⇒ no utility model was wired, and the parse entry points say so.
        self.nl: CalendarNaturalLanguage | None = nl
        #: Held here because each request builds its own `CalDavSync`.
        self.writes: ExclusiveWrites = ExclusiveWrites()

    @property
    def engine(self) -> Engine:
        return self._engine

    # --- calendars --------------------------------------------------------

    async def create_calendar(
        self,
        owner_id: str,
        name: str,
        *,
        tone: str = "nominal",
        caldav_url: str | None = None,
        caldav_username: str | None = None,
        caldav_password: str | None = None,
        read_only: bool = False,
    ) -> CalendarView:
        if not name.strip():
            raise ValueError("calendar name must not be empty")
        calendar = Calendar(
            owner_id=owner_id,
            name_enc=self._vault.encrypt_str(name.strip()),
            tone=tone,
            caldav_url=caldav_url,
            caldav_username_enc=self._seal(caldav_username),
            caldav_password_enc=self._seal(caldav_password),
            read_only=read_only,
        )

        def work(session: Session) -> CalendarView:
            session.add(calendar)
            session.flush()
            return self._calendar_view(calendar)

        return await in_session(self._engine, work)

    async def list_calendars(self, owner_id: str) -> list[CalendarView]:
        def work(session: Session) -> list[CalendarView]:
            rows = session.exec(
                select(Calendar)
                .where(Calendar.owner_id == owner_id)
                .order_by(col(Calendar.created_at))
            ).all()
            return [self._calendar_view(row) for row in rows]

        return await in_session(self._engine, work)

    async def has_calendars(self, owner_id: str) -> bool:
        """Whether a calendar has been added at all — one id, and nothing opened.

        Asked on every turn to decide whether the calendar tools are worth offering,
        which is a yes/no about existence and must be answerable while the vault is
        locked. ``list_calendars`` builds views, and a view decrypts the name.
        """

        def work(session: Session) -> bool:
            query = select(Calendar.id).where(Calendar.owner_id == owner_id).limit(1)
            return session.exec(query).first() is not None

        return await in_session(self._engine, work)

    async def get_calendar(self, owner_id: str, calendar_id: str) -> CalendarView:
        return self._calendar_view(await self._require_calendar(owner_id, calendar_id))

    async def update_calendar(
        self,
        owner_id: str,
        calendar_id: str,
        *,
        name: str | None = None,
        tone: str | None = None,
        caldav_url: str | None = None,
        caldav_username: str | None = None,
        caldav_password: str | None = None,
        read_only: bool | None = None,
    ) -> CalendarView:
        """Apply a partial update. A ``caldav_*`` value of ``""`` clears that field —
        the only way to unbind a calendar from its server through a partial patch, where
        ``None`` already means "leave alone".

        At another ``caldav_url``, the calendar's events forget where they were on the old
        server (`LEFT_BEHIND`): the next sync matches them by ``UID``, and uploads none.
        """
        _ = await self._require_calendar(owner_id, calendar_id)

        def work(session: Session) -> CalendarView:
            calendar = session.get(Calendar, calendar_id)
            assert calendar is not None
            if name is not None:
                if not name.strip():
                    raise ValueError("calendar name must not be empty")
                calendar.name_enc = self._vault.encrypt_str(name.strip())
            if tone is not None:
                calendar.tone = tone
            if caldav_url is not None:
                if caldav_url.rstrip("/") != (calendar.caldav_url or "").rstrip("/"):
                    _forget_server(session, calendar_id)
                calendar.caldav_url = caldav_url or None
            if caldav_username is not None:
                calendar.caldav_username_enc = self._seal(caldav_username or None)
            if caldav_password is not None:
                calendar.caldav_password_enc = self._seal(caldav_password or None)
            if read_only is not None:
                calendar.read_only = read_only
            calendar.updated_at = datetime.now(UTC)
            session.add(calendar)
            session.flush()
            return self._calendar_view(calendar)

        return await in_session(self._engine, work)

    async def delete_calendar(self, owner_id: str, calendar_id: str) -> None:
        """Delete a calendar and every event on it (the FK cascades)."""
        _ = await self._require_calendar(owner_id, calendar_id)

        def work(session: Session) -> None:
            for event in session.exec(
                select(CalendarEvent).where(CalendarEvent.calendar_id == calendar_id)
            ).all():
                session.delete(event)
            calendar = session.get(Calendar, calendar_id)
            if calendar is not None:
                session.delete(calendar)

        await in_session(self._engine, work)

    async def caldav_credentials(
        self, owner_id: str, calendar_id: str
    ) -> tuple[str, str | None, str | None]:
        """The calendar's server URL and decrypted credentials. Raises
        :class:`ValueError` when the calendar isn't bound to a server at all — the sync
        capability's precondition, checked here so it needn't reach into the row itself."""
        calendar = await self._require_calendar(owner_id, calendar_id)
        if not calendar.caldav_url:
            raise ValueError("calendar is not bound to a remote server")
        return (
            calendar.caldav_url,
            self._open(calendar.caldav_username_enc),
            self._open(calendar.caldav_password_enc),
        )

    async def mark_synced(self, owner_id: str, calendar_id: str) -> None:
        """Stamp the calendar as synced *now* — called by the sync capability once a run
        settles, so the surface can show when the remote was last reconciled."""

        def work(session: Session) -> None:
            calendar = session.get(Calendar, calendar_id)
            if calendar is not None and calendar.owner_id == owner_id:
                calendar.last_synced_at = datetime.now(UTC)
                session.add(calendar)

        await in_session(self._engine, work)

    # --- events -----------------------------------------------------------

    async def create_event(
        self,
        owner_id: str,
        calendar_id: str,
        *,
        title: str,
        starts_at: datetime,
        ends_at: datetime | None = None,
        timezone: str = DEFAULT_TIMEZONE,
        all_day: bool = False,
        description: str | None = None,
        location: str | None = None,
        rrule: str | None = None,
        exdates: Sequence[str] = (),
        overrides: Sequence[Override] = (),
        uid: str | None = None,
        remote_href: str | None = None,
        remote_etag: str | None = None,
    ) -> EventView:
        """Store a new event. One with a ``remote_href`` came from the calendar's server, and so
        did its ``exdates``."""
        _ = await self._require_calendar(owner_id, calendar_id)
        start, end, zone_name = normalize_span(starts_at, ends_at, timezone, all_day)
        rule = validated_rrule(rrule, start, end, zone_name, all_day)
        if not title.strip():
            raise ValueError("event title must not be empty")
        cancelled = list(dict.fromkeys(exdates)) if rule or overrides else []

        event = CalendarEvent(
            owner_id=owner_id,
            calendar_id=calendar_id,
            uid=uid or new_uid(),
            title_enc=self._vault.encrypt_str(title.strip()),
            description_enc=self._seal(description),
            location_enc=self._seal(location),
            starts_at=start,
            ends_at=end,
            timezone=zone_name,
            all_day=all_day,
            rrule=rule,
            exdates=cancelled,
            remote_href=remote_href,
            remote_etag=remote_etag,
            remote_exdates=cancelled if remote_href else None,
        )

        def work(session: Session) -> EventView:
            session.add(event)
            session.flush()
            self._overrides.replace(session, event.id, overrides)
            return self._event_view(event, in_order(overrides))

        return await in_session(self._engine, work)

    async def preview_event(
        self, owner_id: str, event_id: str, **edit: Unpack[EventEdit]
    ) -> EventView:
        """The event as an edit would leave it, its cancellations aside, storing nothing.
        Raises :class:`ValueError` for an edit that can't be stored, and
        `overrides.ChangedDatesLost` for one that would lose dates changed on their own."""
        event = await self.get_event(owner_id, event_id)
        after = _edited(event, edit)
        drop = edit.get("drop_changed_dates", False)
        return replace(after, overrides=carry_overrides(event, after, drop=drop))

    async def update_event(
        self,
        owner_id: str,
        event_id: str,
        *,
        calendar_id: str | None = None,
        exdates: Sequence[str] | None = None,
        overrides: Sequence[Override] | None = None,
        server: ServerCopy | None = None,
        **edit: Unpack[EventEdit],
    ) -> EventView:
        """Apply a partial edit to the stored event (the series, when it recurs). A synced
        event also needs it on its server, so callers go through `CalDavSync.update_event`.

        ``exdates`` and ``overrides`` replace the cancellations and the dates changed on their
        own outright, for an importer whose file is the authority. Left out, they follow the
        series (`cancellations.py`, `overrides.py`). An event put on another calendar has no
        copy on a server unless ``server`` says so.
        """
        if overrides is None:
            after = await self.preview_event(owner_id, event_id, **edit)
        else:
            after = _edited(await self.get_event(owner_id, event_id), edit)
            after = replace(after, overrides=in_order(overrides))
        if calendar_id is not None:
            _ = await self._require_calendar(owner_id, calendar_id)

        def work(session: Session) -> EventView:
            event = session.get(CalendarEvent, event_id)
            assert event is not None
            if calendar_id is not None and calendar_id != event.calendar_id:
                event.calendar_id = calendar_id
                event.unsure_href = None
                if server is None or server.href is None:
                    event.remote_href = event.remote_etag = event.remote_exdates = None
            if edit.get("title") is not None:
                event.title_enc = self._vault.encrypt_str(after.title)
            if edit.get("description") is not None:
                event.description_enc = self._seal(after.description)
            if edit.get("location") is not None:
                event.location_enc = self._seal(after.location)
            if server is not None:
                event.remote_href = server.href
                event.remote_etag = server.etag
                event.unsure_href = None
                if server.href is None:
                    event.remote_exdates = None
            _update_cancellations(
                event,
                series_of(after),
                several=bool(after.overrides),
                replacement=exdates,
                server=server.exdates if server else None,
            )
            event.starts_at = after.starts_at
            event.ends_at = after.ends_at
            event.timezone = after.timezone
            event.all_day = after.all_day
            event.rrule = after.rrule
            event.updated_at = datetime.now(UTC)
            session.add(event)
            self._overrides.replace(session, event_id, after.overrides)
            session.flush()
            return self._event_view(event, after.overrides)

        return await in_session(self._engine, work)

    async def record_copy(
        self,
        owner_id: str,
        event_id: str,
        *,
        href: str | None,
        etag: str | None = None,
        exdates: Sequence[str] | None = None,
        unsure_href: str | None = None,
    ) -> EventView:
        """Set where the event's copy on its server is, or where it may be, all ``None`` for
        nowhere, and change nothing else. `update_event` merges the cancellations instead."""

        def work(session: Session) -> EventView:
            event = _owned(session, owner_id, event_id)
            event.remote_href = href
            event.remote_etag = etag
            event.remote_exdates = None if exdates is None else list(exdates)
            event.unsure_href = unsure_href
            session.add(event)
            session.flush()
            return self._event_view(event, self._overrides.of(session, event_id))

        return await in_session(self._engine, work)

    async def delete_event(self, owner_id: str, event_id: str) -> None:
        """Delete the stored event, the whole series when it recurs. A synced event would
        return with the next sync, so callers go through `CalDavSync.delete_event`."""

        def work(session: Session) -> None:
            session.delete(_owned(session, owner_id, event_id))

        await in_session(self._engine, work)

    async def cancel_occurrence(
        self,
        owner_id: str,
        event_id: str,
        occurrence_start: datetime,
        *,
        server: ServerCopy | None = None,
    ) -> EventView:
        """Cancel one instance of the stored series (RFC 5545 ``EXDATE``), by its original
        start, with any change made to it alone; the rule stays intact. A synced series also
        needs it on its server, so callers go through `CalDavSync.cancel_occurrence`.

        ``server`` is the server's copy once it has the cancellation too.
        """
        moment = as_utc(occurrence_start)
        stamp = moment.isoformat()

        def work(session: Session) -> EventView:
            row = _owned(session, owner_id, event_id)
            overrides = self._overrides.of(session, event_id)
            if not row.rrule:
                _require_another_date(row, overrides, moment)
            if stamp not in row.exdates:
                # Reassigned, not appended in place — SQLAlchemy only tracks a JSON
                # column's mutation when the attribute itself is set.
                row.exdates = [*row.exdates, stamp]
            if server is not None:
                known = row.remote_exdates
                if known is not None and stamp not in known:
                    row.remote_exdates = [*known, stamp]
                row.remote_href, row.remote_etag = server.href, server.etag
                row.unsure_href = None
            row.updated_at = datetime.now(UTC)
            session.add(row)
            kept = tuple(each for each in overrides if each.original_start != moment)
            self._overrides.replace(session, event_id, kept)
            session.flush()
            return self._event_view(row, kept)

        return await in_session(self._engine, work)

    async def get_event(self, owner_id: str, event_id: str) -> EventView:
        def work(session: Session) -> EventView:
            row = _owned(session, owner_id, event_id)
            return self._event_view(row, self._overrides.of(session, event_id))

        return await in_session(self._engine, work)

    async def find_by_uid(self, owner_id: str, calendar_id: str, uid: str) -> EventView | None:
        """The event with this iCalendar ``UID`` on this calendar, if any — how ICS import
        and CalDAV sync decide *update* vs *insert*."""

        def work(session: Session) -> EventView | None:
            row = session.exec(
                select(CalendarEvent).where(
                    CalendarEvent.owner_id == owner_id,
                    CalendarEvent.calendar_id == calendar_id,
                    CalendarEvent.uid == uid,
                )
            ).first()
            if row is None:
                return None
            return self._event_view(row, self._overrides.of(session, row.id))

        return await in_session(self._engine, work)

    async def list_events(self, owner_id: str, calendar_id: str | None = None) -> list[EventView]:
        """The stored events (rules, not occurrences), oldest first. The ICS export and
        the sync push read this; a calendar *view* wants `occurrences` instead."""
        wanted = [col(CalendarEvent.owner_id) == owner_id]
        if calendar_id is not None:
            wanted.append(col(CalendarEvent.calendar_id) == calendar_id)
        return await self._events(*wanted)

    # --- the expanded read ------------------------------------------------

    async def occurrences(
        self,
        owner_id: str,
        window_start: datetime,
        window_end: datetime,
        *,
        calendar_ids: list[str] | None = None,
    ) -> list[OccurrenceView]:
        """Everything on the calendar between two instants, recurrences expanded.

        The DB narrows first on the clear timestamp columns: a non-recurring event has to
        overlap the window outright, while a **recurring** one only has to have *started*
        before the window ends — its own end is the first occurrence's, which says nothing
        about where the series reaches. A date moved on its own can be anywhere, so one in the
        window brings its event in too. Those survivors are then expanded in Python.
        """
        lo = as_utc(window_start)
        hi = as_utc(window_end)
        moved_in = select(CalendarOverride.event_id).where(
            col(CalendarOverride.starts_at) <= hi, col(CalendarOverride.ends_at) >= lo
        )
        wanted = [
            col(CalendarEvent.owner_id) == owner_id,
            or_(
                and_(
                    col(CalendarEvent.starts_at) <= hi,
                    or_(
                        col(CalendarEvent.rrule).is_not(None),
                        col(CalendarEvent.ends_at) >= lo,
                    ),
                ),
                col(CalendarEvent.id).in_(moved_in),
            ),
        ]
        if calendar_ids:
            wanted.append(col(CalendarEvent.calendar_id).in_(calendar_ids))

        found = [
            occurrence
            for event in await self._events(*wanted)
            for occurrence in occurrences_of(event, lo, hi)
        ]
        found.sort(key=lambda occurrence: (occurrence.starts_at, occurrence.occurrence_id))
        return found

    async def upcoming(
        self, owner_id: str, *, after: datetime | None = None, limit: int = 10
    ) -> list[OccurrenceView]:
        """The next ``limit`` occurrences from ``after`` (default: now) — the read behind
        "what's on today" and the agent's agenda tool. Each event contributes only its own
        next occurrence before the merge, so one dense daily series can't crowd out
        everything else."""
        moment = as_utc(after) if after is not None else datetime.now(UTC)
        candidates = [
            found
            for event in await self.list_events(owner_id)
            if (found := next_of(event, moment, horizon_days=_UPCOMING_HORIZON_DAYS)) is not None
        ]
        candidates.sort(key=lambda occurrence: (occurrence.starts_at, occurrence.occurrence_id))
        return candidates[:limit]

    # --- internals --------------------------------------------------------

    async def _require_calendar(self, owner_id: str, calendar_id: str) -> Calendar:
        def work(session: Session) -> Calendar | None:
            row = session.get(Calendar, calendar_id)
            return row if row is not None and row.owner_id == owner_id else None

        row = await in_session(self._engine, work)
        if row is None:
            raise NotFoundError(f"calendar {calendar_id!r} not found")
        return row

    async def _events(self, *wanted: ColumnElement[bool]) -> list[EventView]:
        def work(session: Session) -> list[EventView]:
            rows = session.exec(
                select(CalendarEvent).where(*wanted).order_by(col(CalendarEvent.starts_at))
            ).all()
            overrides = self._overrides.read(session, *wanted)
            return [self._event_view(row, overrides.get(row.id, ())) for row in rows]

        return await in_session(self._engine, work)

    def _seal(self, value: str | None) -> str | None:
        return self._vault.encrypt_str(value) if value else None

    def _open(self, token: str | None) -> str | None:
        return self._vault.decrypt_str(token) if token else None

    def _calendar_view(self, row: Calendar) -> CalendarView:
        return CalendarView(
            id=row.id,
            name=self._vault.decrypt_str(row.name_enc),
            tone=row.tone,
            synced=row.caldav_url is not None,
            sync_url=row.caldav_url,
            read_only=row.read_only,
            last_synced_at=row.last_synced_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _event_view(self, row: CalendarEvent, overrides: tuple[Override, ...]) -> EventView:
        return EventView(
            id=row.id,
            calendar_id=row.calendar_id,
            uid=row.uid,
            title=self._vault.decrypt_str(row.title_enc),
            description=self._open(row.description_enc),
            location=self._open(row.location_enc),
            starts_at=as_utc(row.starts_at),
            ends_at=as_utc(row.ends_at),
            timezone=row.timezone,
            all_day=row.all_day,
            rrule=row.rrule,
            exdates=list(row.exdates),
            created_at=row.created_at,
            updated_at=row.updated_at,
            remote_href=row.remote_href,
            remote_etag=row.remote_etag,
            remote_exdates=None if row.remote_exdates is None else list(row.remote_exdates),
            unsure_href=row.unsure_href,
            overrides=overrides,
        )


def _owned(session: Session, owner_id: str, event_id: str) -> CalendarEvent:
    row = session.get(CalendarEvent, event_id)
    if row is None or row.owner_id != owner_id:
        raise NotFoundError(f"event {event_id!r} not found")
    return row


def _edited(event: EventView, edit: EventEdit) -> EventView:
    """The event with an edit applied to its own fields.

    Timing fields are re-normalized **together** — moving an event's start without its
    end, or flipping ``all_day``, changes what the other fields mean, so the effective
    span is recomputed from the merged values rather than patched field by field.
    """
    title = edit.get("title")
    if title is not None and not title.strip():
        raise ValueError("event title must not be empty")
    switched = edit.get("all_day")
    all_day = event.all_day if switched is None else switched
    start, end, zone = normalize_span(
        edit.get("starts_at") or event.starts_at,
        edit.get("ends_at") or event.ends_at,
        edit.get("timezone") or event.timezone,
        all_day,
    )
    rrule = None if edit.get("clear_rrule") else edit.get("rrule")
    if rrule is None and event.rrule and not edit.get("clear_rrule"):
        followed = following_start(
            event.rrule,
            event.starts_at.astimezone(parse_zone(event.timezone)),
            start.astimezone(parse_zone(zone)),
        )
        rrule = carry_until(
            Series(event.starts_at, event.timezone, event.all_day, event.rrule),
            Series(start, zone, all_day, followed),
        )
    description, location = edit.get("description"), edit.get("location")
    return replace(
        event,
        title=event.title if title is None else title.strip(),
        description=event.description if description is None else description or None,
        location=event.location if location is None else location or None,
        starts_at=start,
        ends_at=end,
        timezone=zone,
        all_day=all_day,
        rrule=validated_rrule(rrule, start, end, zone, all_day),
    )


def _require_another_date(
    event: CalendarEvent, overrides: tuple[Override, ...], gone: datetime
) -> None:
    """Raise :class:`ValueError` unless an event without a rule shows a date besides ``gone``."""
    if not overrides:
        raise ValueError("event does not recur; delete it instead")
    dates = {as_utc(event.starts_at), *(each.original_start for each in overrides)}
    if dates <= {gone, *cancelled_instants(event.exdates)}:
        raise ValueError("that is the event's last date, so delete the event instead")


def _forget_server(session: Session, calendar_id: str) -> None:
    for event in session.exec(
        select(CalendarEvent).where(CalendarEvent.calendar_id == calendar_id)
    ).all():
        if event.remote_href is not None:
            event.remote_href = LEFT_BEHIND
        event.remote_etag = event.remote_exdates = event.unsure_href = None
        session.add(event)


def _update_cancellations(
    event: CalendarEvent,
    new: Series | None,
    *,
    several: bool,
    replacement: Sequence[str] | None,
    server: Sequence[str] | None,
) -> None:
    """Set the event's cancellations for the series it is about to become. Call it before the
    event's own timing changes. ``several`` says that it has dates to cancel without a rule."""
    known = event.remote_exdates
    if new is None:
        given = server if server is not None else replacement
        event.exdates = list(dict.fromkeys(event.exdates if given is None else given))
        if not several:
            event.exdates = []
        if known is not None or server is not None:
            event.remote_exdates = list(event.exdates)
        return
    old = (
        Series(as_utc(event.starts_at), event.timezone, event.all_day, event.rrule)
        if event.rrule
        else None
    )
    if server is not None:
        event.exdates = merge_server_cancellations(event.exdates, known, server, old, new)
        event.remote_exdates = list(server)
        return
    if replacement is not None:
        event.exdates = list(dict.fromkeys(replacement))
    else:
        event.exdates = carry_cancellations(event.exdates, old, new) if old else []
    if known is not None:
        event.remote_exdates = carry_cancellations(known, old, new) if old else []
