"""The operator's own changes to events: on the calendar's server first, then here.

For an event that has a copy on a server, each change

- **goes to the server first.** A refusal changes nothing in either place, instead of a change
  here that the next sync undoes.
- **reads back after a lost answer.** What the server then holds decides whether the change was
  made. When that can't be read either, the failure says the outcome is unknown.
- **runs alone and to its end** (`exclusive.py`).

An event without one is only changed here. Where an event has guests, a scheduling server
(RFC 6638) tells them, or tells the organizer what the operator declined.

Failures are a :class:`ValueError` for something this calendar can't do, and `DavError` or
`SSRFError` for a server that failed or refused.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Unpack

from core.exceptions import SSRFError
from services.calendar.caldav_move import EventMove
from services.calendar.dav import DavCollection, DavError, DavGone, DavRefused, OutcomeUnknown
from services.calendar.exclusive import CalendarBusy, exclusively
from services.calendar.ics import parse_ics
from services.calendar.ics_document import SeriesMismatch
from services.calendar.ics_edit import (
    only_some_dates,
    organized_elsewhere,
    schedule_in,
    schedule_of,
    with_edits,
    without_occurrence,
)
from services.calendar.remote import Connector, RemoteCalendar, Remotes, failure_reason
from services.calendar.service import (
    CalendarService,
    CalendarView,
    EventEdit,
    EventView,
    ServerCopy,
)


class EventChanges:
    def __init__(self, calendars: CalendarService, *, connector: Connector = DavCollection) -> None:
        self._calendars: CalendarService = calendars
        self._remotes: Remotes = Remotes(calendars, connector)

    async def delete_event(self, owner_id: str, event_id: str) -> None:
        """Delete an event, the whole series when it recurs."""

        async def work(event: EventView) -> None:
            href = await self._remotes.href_of(owner_id, event)
            if href is not None:
                async with await self._remotes.opened(owner_id, event.calendar_id) as remote:
                    await self._delete_copy(remote, event, href)
            await self._calendars.delete_event(owner_id, event_id)

        await self._alone(owner_id, event_id, work)

    async def cancel_occurrence(
        self, owner_id: str, event_id: str, occurrence_start: datetime
    ) -> EventView:
        """Delete one occurrence of a series and leave the rest."""

        async def work(event: EventView) -> EventView:
            return await self._cancel(owner_id, event, occurrence_start)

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
                target = await self._calendars.get_calendar(owner_id, calendar_id)
                if target.read_only:
                    raise ValueError("that calendar is read-only, so the event can't go there")
            edited = await self._edit(owner_id, event, edit)
            return edited if target is None else await self._move(owner_id, event, edited, target)

        return await self._alone(owner_id, event_id, work, also=calendar_id)

    async def change_occurrence(
        self,
        owner_id: str,
        event_id: str,
        occurrence_start: datetime,
        **edit: Unpack[EventEdit],
    ) -> EventView:
        """Change one occurrence of a series: it is cancelled in the series, and an event of
        its own holds the changes, keeping the series' length where no new end is given. That
        event reaches the server with the next sync, as any new one does.
        """

        async def work(series: EventView) -> EventView:
            starts_at = edit.get("starts_at") or occurrence_start
            location, description = edit.get("location"), edit.get("description")
            # Made first: it can be taken back, and the server's cancellation can't.
            created = await self._calendars.create_event(
                owner_id,
                series.calendar_id,
                title=edit.get("title") or series.title,
                starts_at=starts_at,
                ends_at=edit.get("ends_at") or starts_at + (series.ends_at - series.starts_at),
                timezone=series.timezone,
                all_day=series.all_day,
                location=series.location if location is None else location,
                description=series.description if description is None else description,
            )
            try:
                _ = await self._cancel(owner_id, series, occurrence_start)
            except OutcomeUnknown as exc:
                raise OutcomeUnknown(
                    "the changed event was added, but the server didn't answer, so the original "
                    + "may still be in the series; sync, and delete that date if it is"
                ) from exc
            except Exception:
                await self._calendars.delete_event(owner_id, created.id)
                raise
            return created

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
            return await work(event)

        return await exclusively([calendar_id, also] if also else [calendar_id], locked)

    async def _delete_copy(self, remote: RemoteCalendar, event: EventView, href: str) -> None:
        try:
            document, etag = await self._remotes.current(remote, event, href)
        except DavGone:
            return
        if only_some_dates(document, event.uid):
            raise DavRefused(
                "you are invited to several dates of this series and only one shows here, but "
                + "deleting it would decline them all; do it where the calendar is kept"
            )
        await self._remotes.remove(remote, href, etag)

    async def _cancel(self, owner_id: str, event: EventView, start: datetime) -> EventView:
        # The store refuses an event that doesn't recur.
        href = await self._remotes.href_of(owner_id, event) if event.rrule else None
        if href is None:
            return await self._calendars.cancel_occurrence(owner_id, event.id, start)

        def change(document: str) -> str | None:
            try:
                return without_occurrence(document, event.uid, start)
            except SeriesMismatch as exc:
                if schedule_in(document, event.uid) != schedule_of(event):
                    raise SeriesMismatch(
                        "the times of this series were changed only here, so the server has no "
                        + "such date; change its time once more to send it, then try again"
                    ) from exc
                raise SeriesMismatch(f"{exc}; delete it where the calendar is kept") from exc

        async with await self._remotes.opened(owner_id, event.calendar_id) as remote:
            _, etag = await self._remotes.rewrite(remote, event, href, change)
        return await self._calendars.cancel_occurrence(
            owner_id, event.id, start, on_server=True, remote_etag=etag
        )

    async def _edit(self, owner_id: str, event: EventView, edit: EventEdit) -> EventView:
        after = await self._calendars.preview_event(owner_id, event.id, **edit)
        if after == event:
            return event
        href = await self._remotes.href_of(owner_id, event)
        if href is None:
            return await self._calendars.update_event(owner_id, event.id, **edit)
        _, username, _ = await self._calendars.caldav_credentials(owner_id, event.calendar_id)

        def change(document: str) -> str | None:
            changed = with_edits(document, event.uid, event, after)
            if changed is not None and organized_elsewhere(document, username):
                raise SeriesMismatch("only the event's organizer can change it")
            return changed

        async with await self._remotes.opened(owner_id, event.calendar_id) as remote:
            document, etag = await self._remotes.rewrite(remote, event, href, change)
            if organized_elsewhere(document, username) is not False:
                await _confirm(remote, href, event, after)
        exdates = None
        if schedule_of(event) != schedule_of(after):
            exdates = next((e.exdates for e in parse_ics(document) if e.uid == event.uid), None)
        copy = ServerCopy(href, etag, exdates)
        return await self._calendars.update_event(owner_id, event.id, server=copy, **edit)

    async def _move(
        self, owner_id: str, event: EventView, edited: EventView, target: CalendarView
    ) -> EventView:
        try:
            return await EventMove(self._calendars, self._remotes).move(owner_id, edited, target)
        except (DavError, SSRFError, ValueError) as exc:
            if edited == event:
                raise
            reason = str(exc) if isinstance(exc, ValueError) else failure_reason(exc)
            raise DavError(
                f"the other changes were saved, but the move wasn't finished: {reason}"
            ) from exc


async def _confirm(remote: RemoteCalendar, href: str, event: EventView, after: EventView) -> None:
    """Check that the server kept an edit to an event someone else may organize: it may accept
    a guest's change and put the organizer's version back."""
    try:
        document, _ = await remote.fetch(href)
    except (DavError, SSRFError) as exc:
        raise OutcomeUnknown(
            "the server took the change, but it isn't known whether it kept it; sync to find out"
        ) from exc
    try:
        kept = with_edits(document, event.uid, event, after) is None
    except SeriesMismatch:
        kept = False
    if not kept:
        raise DavRefused(
            "the server did not keep the change, because only the event's organizer can make it"
        )
