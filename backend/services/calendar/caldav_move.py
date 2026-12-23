"""Moving an event to another calendar, with its copy on the server.

- **Between two calendars of one account**, the server moves its own object. It tells no guest
  about it (RFC 6638 §3.2.3.4) and nothing is lost.
- **Between two servers**, the event is created on the new one from the old one's document,
  then deleted from the old. That deletion would tell guests that the event is cancelled, so an
  event with guests is refused.
- **To a calendar with no server**, the copy is deleted, so an event is refused when it has
  guests or dates that only its document holds, such as extra ones (``RDATE``).
- **From a calendar with no server**, the next sync uploads it, as it does any event made here.

When a server's answer to the last step is lost, the event is left so that the next sync, or
moving it again, finishes: never deleted from both, and never doubled without saying so. The
same holds when the move is cut off after any step (`exclusive.py`). So a copy is deleted only
while another is known to exist: on the other server, or here without a link to the one deleted.
"""

from __future__ import annotations

from core.exceptions import SSRFError
from services.calendar.dav import (
    DavError,
    DavFailed,
    DavGone,
    DavNotSent,
    DavRefused,
    OutcomeUnknown,
)
from services.calendar.ics import parse_ics
from services.calendar.ics_files import complete_from
from services.calendar.ics_guests import has_guests, only_a_server_holds
from services.calendar.remote import (
    RemoteCalendar,
    Remotes,
    failure_reason,
    holds,
    may_be_late,
    raise_if_late,
    read_back,
    surely_not_made,
)
from services.calendar.service import CalendarService
from services.calendar.views import CalendarView, EventView, ServerCopy

_IN_BOTH = "the event may now be in both calendars, so move it again to finish"
_ANOTHER_VERSION = "that calendar already has another version of this event"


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
            moved = await self._move_within(owner_id, source, event, href, target, document, etag)
        return moved or await self._copy_over(
            owner_id, source, event, href, target, twin, document, etag
        )

    async def _already_moved(
        self, owner_id: str, event: EventView, target: CalendarView, twin: EventView | None
    ) -> ServerCopy | None:
        """The copy on ``target`` of an event that is gone from its own calendar's server, or
        ``None`` when it isn't there either. Raises `OutcomeUnknown` when that can't be told."""
        if not target.synced:
            return None
        async with await self._remotes.opened(owner_id, target.id) as destination:
            there = (twin.remote_href if twin else None) or destination.address_for(event.uid)
            try:
                document, _ = await destination.fetch(there)
                found = any(entry.uid == event.uid for entry in parse_ics(document))
            except DavGone:
                return None
            except (DavError, SSRFError, ValueError) as exc:
                raise OutcomeUnknown(
                    "the event has left its calendar on the server, and the other calendar can't "
                    + "be read to see whether it arrived there; sync both to find out"
                ) from exc
        return ServerCopy(there, None) if found else None

    async def _move_within(
        self,
        owner_id: str,
        source: RemoteCalendar,
        event: EventView,
        href: str,
        target: CalendarView,
        document: str,
        etag: str | None,
    ) -> ServerCopy | None:
        """Have the server move its object, or ``None`` when that isn't possible."""
        _, *account = await self._calendars.caldav_credentials(owner_id, event.calendar_id)
        url, *other = await self._calendars.caldav_credentials(owner_id, target.id)
        if account != other:
            return None
        try:
            moved = await source.move(href, etag, event.uid, url)
        except DavError as exc:
            if surely_not_made(exc):
                raise
            try:
                _ = await read_back(source, href, exc)
            except DavGone:
                copy = await self._already_moved(owner_id, event, target, None)
                if copy is None:
                    raise
                return copy
            raise_if_late(exc)
            # Behind a gateway, some servers answer every move so (RFC 4918 §9.9.4). Copying
            # does it instead, but not for guests, who would be told of a cancellation.
            if isinstance(exc, DavFailed) and exc.status == 502 and not has_guests(document):
                return None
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
            # The version this call made, when it surely made the copy and may delete it again.
            made: tuple[str, str | None] | None = None
            there = twin.remote_href if twin else None
            if there is None:
                there = destination.address_for(event.uid)
                try:
                    made = await destination.put(event.uid, document)
                    there = made[0]
                except DavError as exc:
                    await _require_copy(destination, there, document, exc)
            else:
                try:
                    same = await holds(destination, there, document)
                except DavGone as exc:
                    raise DavRefused("the other calendar has changed; sync it, then retry") from exc
                if not same:
                    raise DavRefused(_ANOTHER_VERSION)
            try:
                await self._remotes.remove(source, href, etag)
            except DavRefused as exc:
                if made is None:
                    raise DavError(f"{_IN_BOTH}: {exc}") from exc
                await _undo(source, href, destination, made, exc)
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
        """Delete the server's copy of an event that is to live only here.

        The event is unlinked from the copy first. A sync deletes a linked event whose copy is
        gone, and matches or uploads an unlinked one. The link comes back only once the copy is
        seen to have stayed. Until then a later change looks for it first (`uploads.py`).
        """
        if has_guests(document):
            raise DavRefused(
                "the event is with other people, and taking it off the server would tell them "
                + "it is cancelled"
            )
        if only_a_server_holds(document):
            raise DavRefused("the series has dates that only its server can hold")
        entry = next((each for each in parse_ics(document) if each.uid == event.uid), None)
        if entry is not None:
            _ = await complete_from(self._calendars, owner_id, event, entry)
        _ = await self._calendars.record_copy(owner_id, event.id, href=None, unsure_href=href)
        try:
            await self._remotes.remove(source, href, etag)
        except (DavError, SSRFError) as exc:
            # The guard on addresses stops a request before it is sent.
            stayed = isinstance(exc, SSRFError | DavNotSent)
            if not isinstance(exc, SSRFError | DavNotSent | OutcomeUnknown):
                stayed = await _is_there(source, href)
                if stayed is False:
                    return
            if not stayed:
                raise DavError(f"{failure_reason(exc)}; sync, then move the event again") from exc
            _ = await self._calendars.record_copy(
                owner_id,
                event.id,
                href=href,
                etag=event.remote_etag,
                exdates=event.remote_exdates,
            )
            raise


async def _is_there(remote: RemoteCalendar, href: str) -> bool | None:
    """Whether the server has an object at ``href``, or ``None`` when that can't be told."""
    try:
        _ = await remote.fetch(href)
    except DavGone:
        return False
    except DavError, SSRFError:
        return None
    return True


async def _require_copy(
    destination: RemoteCalendar, there: str, document: str, failure: DavError
) -> None:
    """Return if the copy is at ``there`` although creating it failed. Raises what is known of
    it otherwise."""
    try:
        held = await holds(destination, there, document)
    except (DavError, SSRFError) as exc:
        settled = not may_be_late(failure) if isinstance(exc, DavGone) else surely_not_made(failure)
        if settled:
            raise failure from None
        raise DavError(f"{_IN_BOTH}: {failure_reason(failure)}") from failure
    if not held:
        raise DavRefused(_ANOTHER_VERSION) from failure


async def _undo(
    source: RemoteCalendar,
    href: str,
    destination: RemoteCalendar,
    made: tuple[str, str | None],
    refusal: DavRefused,
) -> None:
    """Delete the copy just made and raise ``refusal``, once the original is seen to have
    stayed. Return if it is gone after all."""
    stayed = await _is_there(source, href)
    if stayed is False:
        return
    if stayed is None:
        raise DavError(f"{_IN_BOTH}: {refusal}") from refusal
    try:
        await destination.delete(*made)
    except DavError, SSRFError:
        raise DavError(f"{_IN_BOTH}: {refusal}") from refusal
    raise refusal
