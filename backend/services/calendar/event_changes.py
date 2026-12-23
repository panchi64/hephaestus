"""The operator's own changes to events: on the calendar's server first, then here.

For an event that has a copy on a server, each change

- **goes to the server first.** A refusal changes nothing in either place, instead of a change
  here that the next sync undoes.
- **reads back after a lost answer.** What the server then holds decides whether the change was
  made. When that can't be read either, the failure says the outcome is unknown.
- **runs alone and to its end**, unless the workspace closes on it (`exclusive.py`).
- **reaches only dates that are stored here.** Where the server's copy has more, nothing is sent,
  and the stored event takes them in.

An event without one is only changed here, once it is certain that it has none (`uploads.py`).
Where an event has guests, a scheduling server (RFC 6638) tells them, or tells the organizer
what the operator declined.

One date of a series is named by its original start, which it keeps when it is moved.

Failures are a :class:`ValueError` for something this calendar can't do, and `DavError` or
`SSRFError` for a server that failed or refused.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Generator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import Unpack

from core.exceptions import SSRFError
from services.calendar.caldav_move import EventMove
from services.calendar.dav import DavCollection, DavError, DavGone, DavRefused, OutcomeUnknown
from services.calendar.edits import edit_to
from services.calendar.exclusive import CalendarBusy
from services.calendar.ics import ParsedEvent, read_events
from services.calendar.ics_dates import with_date, without_occurrence
from services.calendar.ics_document import Document, SeriesMismatch
from services.calendar.ics_edit import schedule_in, with_edits
from services.calendar.ics_files import store_entry
from services.calendar.ics_guests import holds_more_dates, only_some_dates, organized_by
from services.calendar.limits import calendar_instant
from services.calendar.occurrences import (
    date_of,
    edited_date,
    lone_date,
    occurrence_at,
    original_start_of,
    require_another_date,
)
from services.calendar.overrides import in_order
from services.calendar.remote import (
    Connector,
    MoreDatesThere,
    RemoteCalendar,
    Remotes,
    failure_reason,
)
from services.calendar.schedule import schedule_of
from services.calendar.service import CalendarService
from services.calendar.uploads import Uploads
from services.calendar.views import (
    CalendarView,
    DateEdit,
    EventEdit,
    EventView,
    OccurrenceView,
    ServerCopy,
)

type _Change = Callable[[Document], str | None]


class EventChanges:
    def __init__(self, calendars: CalendarService, *, connector: Connector = DavCollection) -> None:
        self._calendars: CalendarService = calendars
        self._remotes: Remotes = Remotes(calendars, connector)
        self._uploads: Uploads = Uploads(calendars, self._remotes)

    async def delete_event(self, owner_id: str, event_id: str) -> None:
        """Delete an event, the whole series when it recurs."""

        async def work(event: EventView) -> None:
            event = await self._uploads.settled(owner_id, event, upload=False)
            href = await self._remotes.href_of(owner_id, event)
            if href is not None:
                async with await self._remotes.opened(owner_id, event.calendar_id) as remote:
                    await self._delete_copy(remote, event, href)
            await self._calendars.delete_event(owner_id, event_id)

        await self._alone(owner_id, event_id, work)

    async def cancel_occurrence(
        self, owner_id: str, event_id: str, start: datetime, *, shown: bool = False
    ) -> EventView:
        """Delete one date of a series, with any change made to it alone, and leave the rest.

        ``start`` is the date's original start, or with ``shown`` the one it shows at now.
        """

        async def work(event: EventView) -> EventView:
            original = original_start_of(event, start) if shown else calendar_instant(start)
            require_another_date(event, original)
            event = await self._uploads.settled(owner_id, event, upload=True)
            copy = await self._cancel_on_server(owner_id, event, original)
            return await self._calendars.cancel_occurrence(
                owner_id, event_id, original, server=copy
            )

        return await self._alone(owner_id, event_id, work)

    async def update_event(
        self,
        owner_id: str,
        event_id: str,
        *,
        calendar_id: str | None = None,
        **edit: Unpack[EventEdit],
    ) -> EventView:
        """Edit an event, the whole series when it recurs. Only what the edit changes is
        written to the server's copy.

        ``calendar_id`` moves the event to another calendar after the edit (`caldav_move.py`).
        A failed move says so when the edit before it was saved.
        """

        async def work(event: EventView) -> EventView:
            target = None
            if calendar_id is not None and calendar_id != event.calendar_id:
                target = await self._calendars.writable_calendar(owner_id, calendar_id)
            edited = await self._edit(owner_id, event, edit)
            return edited if target is None else await self._move(owner_id, event, edited, target)

        return await self._alone(owner_id, event_id, work, also=calendar_id)

    async def change_occurrence(
        self,
        owner_id: str,
        event_id: str,
        start: datetime,
        *,
        shown: bool = False,
        **edit: Unpack[DateEdit],
    ) -> OccurrenceView:
        """Change one date of a series, which stays in the series, and leave the rest. A date
        changed before is changed further. ``start`` is as for `cancel_occurrence`."""

        async def work(event: EventView) -> OccurrenceView:
            original = original_start_of(event, start) if shown else calendar_instant(start)
            before = date_of(event, original)
            after = edited_date(before, edit)
            if after == before:
                return occurrence_at(event, original)
            event = await self._uploads.settled(owner_id, event, upload=True)
            others = (each for each in event.overrides if each.original_start != original)
            overrides, copy = in_order([*others, after]), None
            href = await self._remotes.href_of(owner_id, event)
            if href is not None:

                def change(document: Document) -> str | None:
                    with _explained(document, event, "change"):
                        return with_date(document, event.uid, before, after)

                held, etag = await self._write_as_organizer(owner_id, event, href, change)
                entry = _entry_in(held, event)
                overrides = overrides if entry is None else entry.overrides
                copy = ServerCopy(href, etag)
            stored = await self._calendars.update_event(
                owner_id, event_id, overrides=overrides, server=copy
            )
            return occurrence_at(stored, original)

        return await self._alone(owner_id, event_id, work)

    async def _alone[T](
        self,
        owner_id: str,
        event_id: str,
        work: Callable[[EventView], Coroutine[object, object, T]],
        *,
        also: str | None = None,
    ) -> T:
        """Run ``work`` on the event as it is once nothing else writes to its calendar."""
        calendar_id = (await self._calendars.get_event(owner_id, event_id)).calendar_id

        async def locked() -> T:
            event = await self._calendars.get_event(owner_id, event_id)
            if event.calendar_id != calendar_id:
                raise CalendarBusy("the event was just moved to another calendar; try again")
            try:
                return await work(event)
            except MoreDatesThere as exc:
                if await self._took_in(owner_id, event, exc):
                    raise DavRefused(
                        "the server has more dates of this event than were shown here, so nothing "
                        + "was changed there; the calendar now has them all, so look at the event "
                        + "again, then retry"
                    ) from exc
                raise

        involved = [calendar_id, also] if also else [calendar_id]
        return await self._calendars.writes.run(involved, locked)

    async def _took_in(self, owner_id: str, event: EventView, there: MoreDatesThere) -> bool:
        """Store the event as the server has it, if that makes it show every date there. A sync
        wouldn't, as the copy hasn't changed since the last one."""
        document = Document(there.document)
        entry = _entry_in(document, event)
        if entry is None:
            return False
        taken = replace(
            event,
            starts_at=entry.starts_at,
            rrule=entry.rrule,
            exdates=entry.exdates,
            overrides=entry.overrides,
            changed_dates_read=True,
        )
        if holds_more_dates(document, taken):
            return False
        copy = replace(there.copy, exdates=entry.exdates)
        try:
            _ = await store_entry(
                self._calendars, owner_id, event.calendar_id, entry, event, server=copy
            )
        except ValueError:
            return False
        return True

    async def _delete_copy(self, remote: RemoteCalendar, event: EventView, href: str) -> None:
        try:
            document, etag = await self._remotes.current(remote, event, href)
        except DavGone:
            return
        if only_some_dates(document, event.uid):
            raise DavRefused(
                "you are invited to several dates of this series but not to the series, and "
                + "deleting it would decline them all; do it where the calendar is kept"
            )
        await self._remotes.remove(remote, href, etag)

    async def _cancel_on_server(
        self, owner_id: str, event: EventView, start: datetime
    ) -> ServerCopy | None:
        """Cancel the date in the server's copy and return that, or ``None`` when there is no
        copy. A guest may do so too, which declines the date."""
        href = await self._remotes.href_of(owner_id, event)
        if href is None:
            return None

        def change(document: Document) -> str | None:
            with _explained(document, event, "delete"):
                return without_occurrence(document, event.uid, start)

        async with await self._remotes.opened(owner_id, event.calendar_id) as remote:
            _, etag = await self._remotes.rewrite(remote, event, href, change)
        return ServerCopy(href, etag)

    async def _write_as_organizer(
        self, owner_id: str, event: EventView, href: str, change: _Change
    ) -> tuple[Document, str | None]:
        """Make a change that only the event's organizer may, and return the server's document
        and the etag to store."""
        _, username, _ = await self._calendars.caldav_credentials(owner_id, event.calendar_id)
        username = username or ""
        async with await self._remotes.opened(owner_id, event.calendar_id) as remote:
            check = partial(_require_organizer, remote, username)
            text, etag = await self._remotes.rewrite(remote, event, href, change, check=check)
            document = Document(text)
            if not organized_by(document, [username]):
                await _confirm(remote, href, change)
        return document, etag

    async def _edit(self, owner_id: str, event: EventView, edit: EventEdit) -> EventView:
        after = await self._calendars.preview_event(owner_id, event.id, **edit)
        if after == event:
            return event
        event = await self._uploads.settled(owner_id, event, upload=True)
        href = await self._remotes.href_of(owner_id, event)
        if href is None:
            return await self._calendars.update_event(owner_id, event.id, **edit)
        drop = edit.get("drop_changed_dates", ())

        def change(document: Document) -> str | None:
            return with_edits(document, event.uid, event, after, drop_dates=drop)

        document, etag = await self._write_as_organizer(owner_id, event, href, change)
        entry = _entry_in(document, event)
        rescheduled = schedule_of(event) != schedule_of(after)
        copy = ServerCopy(href, etag, entry.exdates if entry and rescheduled else None)
        if lone_date(event) is not None:
            # The edit's times are that date's, not those of the event it is held in.
            edit = edit_to(after)
        return await self._calendars.update_event(
            owner_id,
            event.id,
            overrides=entry.overrides if entry else after.overrides,
            server=copy,
            **edit,
        )

    async def _move(
        self, owner_id: str, event: EventView, edited: EventView, target: CalendarView
    ) -> EventView:
        try:
            settled = await self._uploads.settled(owner_id, edited, upload=False)
            return await EventMove(self._calendars, self._remotes).move(owner_id, settled, target)
        except (DavError, SSRFError, ValueError) as exc:
            if edited == event:
                raise
            reason = str(exc) if isinstance(exc, ValueError) else failure_reason(exc)
            if isinstance(exc, OutcomeUnknown):
                raise OutcomeUnknown(
                    f"the other changes were saved. As for the move: {reason}"
                ) from exc
            raise DavError(
                f"the other changes were saved, but the move wasn't finished: {reason}"
            ) from exc


def _entry_in(document: Document, event: EventView) -> ParsedEvent | None:
    entries = read_events(document.components).events
    return next((entry for entry in entries if entry.uid == event.uid), None)


@contextmanager
def _explained(document: Document, event: EventView, what: str) -> Generator[None]:
    """Say what to do about a date that the server's copy of a series doesn't have."""
    try:
        yield
    except SeriesMismatch as exc:
        try:
            only_here = schedule_in(document, event.uid) != schedule_of(event)
        except SeriesMismatch:
            only_here = False
        if only_here:
            raise SeriesMismatch(
                "the times of this series were changed only here, so the server has no "
                + "such date; change its time once more to send it, then try again"
            ) from exc
        raise SeriesMismatch(f"{exc}; {what} it where the calendar is kept") from exc


async def _require_organizer(remote: RemoteCalendar, username: str, document: Document) -> None:
    """Raise `DavRefused` unless the operator is seen to organize the event. A lenient server
    would keep a guest's change, and their copy would no longer match the organizer's."""
    if organized_by(document, [username]):
        return
    try:
        addresses = await remote.own_addresses()
    except DavError, SSRFError:
        addresses = set[str]()
    if not organized_by(document, {username, *addresses}):
        raise DavRefused("only the event's organizer can change it")


async def _confirm(remote: RemoteCalendar, href: str, change: _Change) -> None:
    """Check that the server kept a change to an event organized under an address other than
    the sign-in's: it may accept the change and put the earlier version back."""
    try:
        document, _ = await remote.fetch(href)
    except (DavError, SSRFError) as exc:
        raise OutcomeUnknown(
            "the server took the change, but it isn't known whether it kept it; sync to find out"
        ) from exc
    try:
        kept = change(Document(document)) is None
    except SeriesMismatch:
        kept = False
    if not kept:
        raise DavRefused("the server did not keep the change to an event with an organizer")
