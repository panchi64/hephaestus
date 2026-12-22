"""Moving an event to another calendar, with its copy on the server.

- **Between two calendars of one account**, the server moves its own object. It tells no guest
  about it (RFC 6638 §3.2.3.4) and nothing is lost.
- **Between two servers**, the event is created on the new one from the old one's document,
  then deleted from the old. That deletion would tell guests that the event is cancelled, so an
  event with guests is refused.
- **To a calendar with no server**, the copy is deleted, so an event is refused when it has
  guests or dates that only its document holds.
- **From a calendar with no server**, the next sync uploads it, as it does any event made here.

When a server's answer to the last step is lost, the event is left so that the next sync, or
moving it again, finishes: never deleted from both, and never doubled without saying so.
"""

from __future__ import annotations

from core.exceptions import SSRFError
from services.calendar.dav import DavError, DavGone, DavRefused
from services.calendar.ics import parse_ics
from services.calendar.ics_edit import has_guests, only_a_server_holds
from services.calendar.remote import (
    RemoteCalendar,
    Remotes,
    failure_reason,
    read_back,
    same_events,
)
from services.calendar.service import CalendarService, CalendarView, EventView, ServerCopy

_IN_BOTH = "the event may now be in both calendars, so move it again to finish"


class EventMove:
    def __init__(self, calendars: CalendarService, remotes: Remotes) -> None:
        self._calendars: CalendarService = calendars
        self._remotes: Remotes = remotes

    async def move(self, owner_id: str, event: EventView, target: CalendarView) -> EventView:
        """Put ``event`` on ``target``, and return it as stored there.

        Raises :class:`ValueError` when either calendar can't take part, and `DavError` or
        `SSRFError` when a server fails or refuses.
        """
        href = await self._remotes.href_of(owner_id, event)
        twin = await self._calendars.find_by_uid(owner_id, target.id, event.uid)
        # A twin on a server may be this event, copied by a try whose answer was lost.
        if twin is not None and not (href and twin.remote_href):
            raise ValueError("that calendar already has this event")
        copy: ServerCopy | None = None
        if href is not None:
            async with await self._remotes.opened(owner_id, event.calendar_id) as source:
                try:
                    document, etag = await self._remotes.current(source, event, href)
                except DavGone:
                    copy = await self._already_moved(owner_id, event, target, twin)
                    if copy is None:
                        raise
                else:
                    copy = await self._move_copy(
                        owner_id, source, event, href, target, twin, document, etag
                    )
        if twin is not None:
            await self._calendars.delete_event(owner_id, event.id)
            return twin
        return await self._calendars.update_event(
            owner_id, event.id, calendar_id=target.id, server=copy
        )

    async def _move_copy(
        self,
        owner_id: str,
        source: RemoteCalendar,
        event: EventView,
        href: str,
        target: CalendarView,
        twin: EventView | None,
        document: str,
        etag: str | None,
    ) -> ServerCopy | None:
        """Move the server's copy, and return where it is now: nowhere for a local calendar."""
        if not target.synced:
            await self._take_off(owner_id, source, event, href, document, etag)
            return None
        moved = None
        if twin is None:
            moved = await self._move_within(owner_id, source, event, href, target, etag)
        return moved or await self._copy_over(
            owner_id, source, event, href, target, twin, document, etag
        )

    async def _already_moved(
        self, owner_id: str, event: EventView, target: CalendarView, twin: EventView | None
    ) -> ServerCopy | None:
        """The copy that an earlier try made before its last answer was lost, if there is one."""
        if not target.synced:
            return None
        async with await self._remotes.opened(owner_id, target.id) as destination:
            there = (twin.remote_href if twin else None) or destination.address_for(event.uid)
            try:
                document, _ = await destination.fetch(there)
                found = any(entry.uid == event.uid for entry in parse_ics(document))
            except DavRefused, ValueError:
                return None
        return ServerCopy(there, None) if found else None

    async def _move_within(
        self,
        owner_id: str,
        source: RemoteCalendar,
        event: EventView,
        href: str,
        target: CalendarView,
        etag: str | None,
    ) -> ServerCopy | None:
        """Have the server move its object, or ``None`` when that isn't possible."""
        _, *account = await self._calendars.caldav_credentials(owner_id, event.calendar_id)
        url, *other = await self._calendars.caldav_credentials(owner_id, target.id)
        if account != other:
            return None
        try:
            moved = await source.move(href, etag, event.uid, url)
        except DavRefused:
            raise
        except DavError as exc:
            try:
                _ = await read_back(source, href, exc)
            except DavGone:
                copy = await self._already_moved(owner_id, event, target, None)
                if copy is None:
                    raise
                return copy
            raise
        return None if moved is None else ServerCopy(moved, None)

    async def _copy_over(
        self,
        owner_id: str,
        source: RemoteCalendar,
        event: EventView,
        href: str,
        target: CalendarView,
        twin: EventView | None,
        document: str,
        etag: str | None,
    ) -> ServerCopy:
        if has_guests(document):
            raise DavRefused(
                "the event is with other people, and moving it would tell them it is cancelled"
            )
        async with await self._remotes.opened(owner_id, target.id) as destination:
            created = False
            there = twin.remote_href if twin else None
            if there is None:
                try:
                    there, _ = await destination.put(event.uid, document)
                    created = True
                except DavError as exc:
                    there = destination.address_for(event.uid)
                    created = not isinstance(exc, DavRefused)
                    try:
                        held = await _holds(destination, there, document)
                    except DavError, SSRFError:
                        if not created:
                            raise exc from None
                        raise DavError(f"{_IN_BOTH}: {failure_reason(exc)}") from exc
                    if not held:
                        raise
            elif not await _holds(destination, there, document):
                raise DavRefused("that calendar already has another version of this event")
            try:
                await self._remotes.remove(source, href, etag)
            except DavRefused as exc:
                if not created:
                    raise DavError(f"{_IN_BOTH}: {exc}") from exc
                await _undo(destination, there, exc)
                raise
            except (DavError, SSRFError) as exc:
                raise DavError(f"{_IN_BOTH}: {failure_reason(exc)}") from exc
        return ServerCopy(there, None)

    async def _take_off(
        self,
        owner_id: str,
        source: RemoteCalendar,
        event: EventView,
        href: str,
        document: str,
        etag: str | None,
    ) -> None:
        """Delete the server's copy of an event that is to live only here."""
        if has_guests(document):
            raise DavRefused(
                "the event is with other people, and taking it off the server would tell them "
                + "it is cancelled"
            )
        if only_a_server_holds(document):
            raise DavRefused("the series has changed dates that only its server can hold")
        try:
            await self._remotes.remove(source, href, etag)
        except DavRefused:
            raise
        except DavError as exc:
            # The deletion may still happen. Unlinked, the event is matched again or uploaded
            # by the next sync; linked, that sync would delete the last copy.
            _ = await self._calendars.update_event(
                owner_id, event.id, server=ServerCopy(None, None)
            )
            raise DavError(f"{failure_reason(exc)}; sync, then move the event again") from exc


async def _undo(destination: RemoteCalendar, href: str, cause: DavRefused) -> None:
    """Delete the copy just made, since the original could not be deleted."""
    try:
        await destination.delete(href, None)
    except DavError, SSRFError:
        raise DavError(f"{_IN_BOTH}: {cause}") from cause


async def _holds(remote: RemoteCalendar, href: str, document: str) -> bool:
    """Whether the server has the same event at ``href``."""
    try:
        there, _ = await remote.fetch(href)
    except DavRefused:
        return False
    return same_events(there, document)
