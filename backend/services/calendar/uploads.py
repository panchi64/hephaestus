"""Putting an event made here on its calendar's server, and finding out whether one is there.

A write whose answer never came leaves an event that may be on the server though nothing here
is linked to it. A change to it would then be made only here, and the sync that finds the copy
would undo it. So where the copy may be is recorded before such a write is sent, and stays
until its outcome is known (`EventView.unsure_href`), and a change to an event in that state
starts by settling it.
"""

from __future__ import annotations

from dataclasses import replace

from core.exceptions import SSRFError
from services.calendar.dav import CHANGED, DavError, DavGone, DavNotSent, DavRefused
from services.calendar.ics import export_ics
from services.calendar.remote import (
    RemoteCalendar,
    Remotes,
    failure_reason,
    may_be_late,
    same_events,
    surely_not_made,
)
from services.calendar.service import CalendarService
from services.calendar.views import EventView, ServerCopy


class Uploads:
    def __init__(self, calendars: CalendarService, remotes: Remotes) -> None:
        self._calendars: CalendarService = calendars
        self._remotes: Remotes = remotes

    async def push(self, owner_id: str, remote: RemoteCalendar, event: EventView) -> EventView:
        """Create the event on its calendar's server and link it to its copy there.

        Raises the failure of an upload that isn't seen to have gone through."""
        href, etag = remote.address_for(event.uid), None
        document = export_ics([event]).decode()
        _ = await self._calendars.record_copy(owner_id, event.id, href=None, unsure_href=href)
        try:
            href, etag = await remote.put(event.uid, document)
        except SSRFError, DavNotSent:
            await self._as_open_as_before(owner_id, event)
            raise
        except DavError as exc:
            if surely_not_made(exc):
                _ = await self._forget(owner_id, event)
                raise
            if not await self._arrived(owner_id, remote, event, href, document, exc):
                raise
        copy = ServerCopy(href, etag, event.exdates)
        return await self._calendars.update_event(owner_id, event.id, server=copy)

    async def settled(self, owner_id: str, event: EventView, *, upload: bool) -> EventView:
        """The event once it is known whether it is on its server, with the link to its copy if
        so. That link is stored only with the change it is needed for: a deletion that was
        given up on may still be carried out, and a sync drops a linked event whose copy is gone.

        One that isn't there is uploaded if ``upload``, which also keeps an earlier try that
        arrives late from being carried out. Raises `DavError` when that can't be told, or when
        the copy there says something else.
        """
        href = event.unsure_href
        if href is None:
            return event
        calendar = await self._calendars.get_calendar(owner_id, event.calendar_id)
        if not calendar.synced or calendar.read_only:
            return event
        async with await self._remotes.opened(owner_id, event.calendar_id) as remote:
            try:
                document, etag = await remote.fetch(href)
            except DavGone:
                if upload:
                    return await self._sent_again(owner_id, remote, event)
                return await self._forget(owner_id, event)
            except (DavError, SSRFError) as exc:
                raise _undecided(failure_reason(exc)) from exc
        if not same_events(document, export_ics([event]).decode()):
            raise DavRefused(CHANGED)
        return replace(
            event,
            remote_href=href,
            remote_etag=etag,
            remote_exdates=event.exdates,
            unsure_href=None,
        )

    async def _sent_again(
        self, owner_id: str, remote: RemoteCalendar, event: EventView
    ) -> EventView:
        try:
            return await self.push(owner_id, remote, event)
        except DavError as exc:
            if surely_not_made(exc) and not isinstance(exc, DavNotSent):
                # The server doesn't want it, so it is an event that is only here.
                return await self._calendars.get_event(owner_id, event.id)
            raise _undecided(failure_reason(exc)) from exc

    async def _arrived(
        self,
        owner_id: str,
        remote: RemoteCalendar,
        event: EventView,
        href: str,
        document: str,
        failure: DavError,
    ) -> bool:
        """Whether an upload that failed is seen to have gone through all the same."""
        try:
            held, _ = await remote.fetch(href)
        except DavGone:
            if not may_be_late(failure):
                await self._as_open_as_before(owner_id, event)
            return False
        except DavError, SSRFError:
            return False
        return same_events(held, document)

    async def _as_open_as_before(self, owner_id: str, event: EventView) -> None:
        """Take back the doubt about a try that surely did nothing, but not about one before it."""
        _ = await self._calendars.record_copy(
            owner_id, event.id, href=None, unsure_href=event.unsure_href
        )

    async def _forget(self, owner_id: str, event: EventView) -> EventView:
        return await self._calendars.record_copy(owner_id, event.id, href=None)


def _undecided(reason: str) -> DavError:
    return DavError(
        "an earlier change may have put this event on its server, and that can't be checked now "
        + f"({reason}), so nothing was changed; try again once the server answers"
    )
