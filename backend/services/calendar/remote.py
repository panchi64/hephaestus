"""An event's own copy on its calendar's server: finding it, reading it, and rewriting it."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from typing import Protocol

from core.exceptions import SSRFError
from core.ssrf import bare_url
from services.calendar.dav import (
    CHANGED,
    DavConflict,
    DavError,
    DavFailed,
    DavGone,
    DavNotSent,
    DavRefused,
    DavUnanswered,
    OutcomeUnknown,
    RemoteListing,
)
from services.calendar.ics import read_ics
from services.calendar.ics_document import Document, SeriesMismatch
from services.calendar.ics_guests import holds_more_dates
from services.calendar.service import CalendarService
from services.calendar.views import EventView, ServerCopy


class RemoteCalendar(Protocol):
    """What sync and edits need from a remote collection; narrow so tests need no server."""

    async def objects(self, limit: int) -> RemoteListing: ...
    async def put(self, uid: str, ics: str) -> tuple[str, str | None]: ...
    async def fetch(self, href: str) -> tuple[str, str | None]: ...
    async def replace(self, href: str, ics: str, etag: str | None) -> str | None: ...
    async def move(self, href: str, etag: str | None, uid: str, collection: str) -> str | None: ...
    async def delete(self, href: str, etag: str | None) -> None: ...
    async def own_addresses(self) -> set[str]: ...
    def address_for(self, uid: str) -> str: ...


Connector = Callable[[str, str | None, str | None], AbstractAsyncContextManager[RemoteCalendar]]

_URL = re.compile(r"[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)


def failure_reason(exc: Exception) -> str:
    """Why a server couldn't be used, safe to show: no credential, and nothing from an
    error this module didn't expect."""
    if isinstance(exc, SSRFError):
        if "did not resolve" in str(exc):
            return "the server's address could not be found"
        return "the server's address is not one Hephaestus is allowed to reach"
    if isinstance(exc, DavError):
        return _URL.sub(lambda found: bare_url(found.group()), str(exc))
    return "something unexpected went wrong, and the backend log has the details"


class MoreDatesThere(DavRefused):
    """The copy has more dates than the stored event, which a change to it would reach unseen."""

    def __init__(self, document: str, copy: ServerCopy) -> None:
        super().__init__(
            "the server has more dates of this event than can be shown here, so nothing was "
            + "changed; do it where the calendar is kept"
        )
        self.document: str = document
        self.copy: ServerCopy = copy


def _require_shown(
    event: EventView, document: str, read: Document, href: str, etag: str | None
) -> None:
    if holds_more_dates(read, event):
        raise MoreDatesThere(document, ServerCopy(href, etag))


class Remotes:
    """The servers of the operator's calendars, each opened with its stored credentials."""

    def __init__(self, calendars: CalendarService, connector: Connector) -> None:
        self._calendars: CalendarService = calendars
        self._connector: Connector = connector

    async def opened(
        self, owner_id: str, calendar_id: str
    ) -> AbstractAsyncContextManager[RemoteCalendar]:
        return self._connector(*await self._calendars.caldav_credentials(owner_id, calendar_id))

    async def href_of(self, owner_id: str, event: EventView) -> str | None:
        """Where the event's copy is on its calendar's server, or ``None`` when it has none.
        Raises :class:`ValueError` when it does and the calendar is read-only."""
        calendar = await self._calendars.get_calendar(owner_id, event.calendar_id)
        if not calendar.synced or not event.remote_href:
            return None
        if calendar.read_only:
            raise ValueError("this calendar is read-only, so its server would undo the change")
        return event.remote_href

    @staticmethod
    async def current(
        remote: RemoteCalendar, event: EventView, href: str
    ) -> tuple[str, str | None]:
        """The copy and its etag. Raises `DavRefused` when it isn't the one last synced, and
        `MoreDatesThere` when it has dates that aren't stored."""
        document, etag = await remote.fetch(href)
        if _differs(event.remote_etag, etag):
            raise DavRefused(CHANGED)
        etag = etag or event.remote_etag
        try:
            _require_shown(event, document, Document(document), href, etag)
        except SeriesMismatch as exc:
            raise DavRefused(str(exc)) from exc
        return document, etag

    @staticmethod
    async def rewrite(
        remote: RemoteCalendar,
        event: EventView,
        href: str,
        change: Callable[[Document], str | None],
        *,
        check: Callable[[Document], Awaitable[None]] | None = None,
    ) -> tuple[str, str | None]:
        """Change the server's own copy of an event, and return it with the etag to store.

        ``check`` gets the server's document before a change to it is sent, and raises
        `DavRefused` to stop that.

        ``change`` gets the server's document, which it leaves as it is, and returns its text
        changed, or ``None`` when it already says so, as after a try whose answer was lost. The
        etag is ``None`` when the copy may hold something the stored event lacks, so that the next
        sync reads it.

        Raises `DavRefused` when the server declines, its copy isn't the one last synced, or
        ``change`` can't be made; `MoreDatesThere` when the copy has dates that aren't stored;
        `OutcomeUnknown` when the change may have been made; and another `DavError` when it wasn't.
        """
        document, etag = await remote.fetch(href)
        known = event.remote_etag
        stale = _differs(known, etag)
        try:
            read = Document(document)
            # Without a known etag, the copy may differ because the change was made already.
            if known is not None and not stale:
                _require_shown(event, document, read, href, etag or known)
            changed = change(read)
        except SeriesMismatch as exc:
            raise DavRefused(CHANGED if stale else str(exc)) from exc
        except ValueError as exc:
            if stale:
                raise DavRefused(CHANGED) from exc
            raise
        if changed is None:
            return document, None if stale else known
        if stale:
            raise DavRefused(CHANGED)
        if known is None:
            _require_shown(event, document, read, href, etag)
        if check is not None:
            await check(read)
        held = changed
        try:
            written = await remote.replace(href, changed, etag or known)
        except DavError as exc:
            if surely_not_made(exc):
                raise
            held, written = await read_back(remote, href, exc)
            if not _says(held, change):
                raise_if_late(exc)
                raise
        else:
            if written is None and known is not None:
                held, written = await _reread(remote, href) or (changed, None)
        kept = held == changed or same_events(held, changed)
        return changed, written if kept and known is not None else None

    @staticmethod
    async def remove(remote: RemoteCalendar, href: str, etag: str | None) -> None:
        """Delete the copy. Raises as `rewrite` does."""
        try:
            await remote.delete(href, etag)
        except DavError as exc:
            if surely_not_made(exc):
                raise
            try:
                _ = await read_back(remote, href, exc)
            except DavGone:
                return
            raise_if_late(exc)
            raise


def surely_not_made(exc: DavError) -> bool:
    """Whether a write's failure alone says that the server didn't make it. After any other,
    only what the server holds tells."""
    refused = isinstance(exc, DavRefused) and not isinstance(exc, DavConflict)
    return refused or isinstance(exc, DavNotSent)


def may_be_late(exc: DavError) -> bool:
    """Whether the server may still make a write that failed this way, though what it holds
    doesn't show it yet."""
    timed_out = isinstance(exc, DavFailed) and exc.status == 504
    return timed_out or isinstance(exc, DavUnanswered)


def raise_if_late(exc: DavError) -> None:
    """Raise `OutcomeUnknown` for a write that isn't on the server and may still be made."""
    if may_be_late(exc):
        raise _unknown() from exc


async def read_back(remote: RemoteCalendar, href: str, cause: DavError) -> tuple[str, str | None]:
    """What the server holds after a write whose failure doesn't tell. Raises `DavGone` when
    that is nothing, and `OutcomeUnknown` when it can't be read."""
    try:
        return await remote.fetch(href)
    except DavGone:
        raise
    except DavError, SSRFError:
        raise _unknown() from cause


def _unknown() -> OutcomeUnknown:
    return OutcomeUnknown(
        "the server didn't answer, so it isn't known whether it made the change; sync to find out"
    )


async def holds(remote: RemoteCalendar, href: str, document: str) -> bool:
    """Whether the server has the same event at ``href``. Raises `DavGone` when it has nothing
    there, and another `DavError` or `SSRFError` when that can't be told."""
    there, _ = await remote.fetch(href)
    return same_events(there, document)


async def _reread(remote: RemoteCalendar, href: str) -> tuple[str, str | None] | None:
    """The copy just written, for the etag its server didn't tell, if it can be read."""
    try:
        return await remote.fetch(href)
    except DavError, SSRFError:
        return None


def _says(document: str, change: Callable[[Document], str | None]) -> bool:
    try:
        return change(Document(document)) is None
    except SeriesMismatch:
        return False


def same_events(one: str, other: str) -> bool:
    """Whether two documents hold the same events, overrides included, in what is modelled."""
    try:
        read = [read_ics(document) for document in (one, other)]
    except ValueError:
        return False
    if any(each.unread for each in read):
        return False
    ours, theirs = (
        [replace(event, exdates=sorted(event.exdates)) for event in each.events] for each in read
    )
    return ours == theirs


def _differs(known: str | None, etag: str | None) -> bool:
    """Whether two etags name different versions. The weak mark is ignored: a proxy may add it
    to one of two equal copies."""
    if known is None or etag is None:
        return False
    return known.removeprefix("W/") != etag.removeprefix("W/")
