"""CalDAV sync: reconciling a local calendar with a remote collection (`CAL-2`).

A CalDAV object is an ICS document, so this module owns no parsing: it moves documents
between the server (`dav.py`) and `ics.py`, and merges on ``UID`` exactly as an ICS import
does.

The server URL is operator-supplied, so `dav.py` SSRF-checks every request rather than
trusting it from when it was saved. Credentials are decrypted into locals for one sync and
are never logged, returned or written back.

**Scope.** Sync is pull-authoritative with a first-time push: remote changes win on
conflict, local events that were never pushed are uploaded, and an event the server no
longer has is removed locally, but only when the listing came back whole
(`MAX_REMOTE_OBJECTS`). A sync never deletes from the server: telling a deleted row from one
never created needs a tombstone the schema doesn't carry, and guessing would delete the
operator's data off a server shared with other clients. `CalDavSync.delete_event` does, for
the one event the operator named.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from typing import Protocol
from urllib.parse import urlsplit

from core.exceptions import SSRFError
from services.calendar.dav import DavCollection, DavError, DavRefused, RemoteListing
from services.calendar.ics import export_ics, parse_ics
from services.calendar.service import CalendarService

logger = logging.getLogger(__name__)

# A collection larger than this is synced only up to the cap, and nothing is removed
# locally that pass.
MAX_REMOTE_OBJECTS = 5000


class RemoteCalendar(Protocol):
    """What the reconciler needs from a remote collection; narrow so tests need no server."""

    async def objects(self, limit: int) -> RemoteListing: ...
    async def put(self, uid: str, ics: str) -> tuple[str, str | None]: ...
    async def delete(self, href: str, etag: str | None) -> None: ...


Connector = Callable[[str, str | None, str | None], AbstractAsyncContextManager[RemoteCalendar]]


@dataclass(frozen=True)
class SyncResult:
    """What one reconcile did, in the operator's terms."""

    pulled_created: int = 0
    pulled_updated: int = 0
    pushed: int = 0
    removed_locally: int = 0
    skipped: int = 0


_URL = re.compile(r"[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)


def _bare_url(match: re.Match[str]) -> str:
    """The URL without its credentials or query, either of which can hold a secret."""
    try:
        parts = urlsplit(match.group())
        host = parts.hostname
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return "another address"
    return f"{parts.scheme}://{host}{port}{parts.path}" if host else "another address"


def failure_reason(exc: Exception) -> str:
    """Why a server couldn't be used, safe to show: no credential, and nothing from an
    error this module didn't expect."""
    if isinstance(exc, SSRFError):
        # The guard's own text quotes the URL as saved, password included.
        if "did not resolve" in str(exc):
            return "the server's address could not be found"
        return "the server's address is not one Hephaestus is allowed to reach"
    if isinstance(exc, DavError):
        return _URL.sub(_bare_url, str(exc))
    return "something unexpected went wrong, and the backend log has the details"


class CalDavSync:
    """Reconciles one calendar against its remote collection."""

    def __init__(self, calendars: CalendarService, *, connector: Connector = DavCollection) -> None:
        self._calendars: CalendarService = calendars
        self._connector: Connector = connector

    async def sync(self, owner_id: str, calendar_id: str) -> SyncResult:
        """Pull the remote collection into the local calendar, then push anything local
        that has never been uploaded. Raises :class:`ValueError` when the calendar isn't
        bound to a server and :class:`core.exceptions.SSRFError` when its URL resolves
        somewhere the system refuses to reach."""
        calendar = await self._calendars.get_calendar(owner_id, calendar_id)
        url, username, password = await self._calendars.caldav_credentials(owner_id, calendar_id)
        async with self._connector(url, username, password) as remote:
            listing = await remote.objects(MAX_REMOTE_OBJECTS)
            result = await self._apply_remote(owner_id, calendar_id, listing)
            if not calendar.read_only:
                result = await self._push_local(owner_id, calendar_id, remote, result)

        await self._calendars.mark_synced(owner_id, calendar_id)
        return result

    async def delete_event(self, owner_id: str, event_id: str) -> None:
        """Delete an event, the whole series when it recurs, from its server and then here.

        The server goes first: if it can't be reached or refuses, the event stays in both
        places instead of returning with the next sync. Raises :class:`ValueError` for an
        event that came from a read-only calendar's server, and `DavError` or `SSRFError`
        when the server fails.
        """
        event = await self._calendars.get_event(owner_id, event_id)
        calendar = await self._calendars.get_calendar(owner_id, event.calendar_id)
        if calendar.synced and event.remote_href:
            if calendar.read_only:
                raise ValueError("this calendar is read-only, so the event would come back")
            url, username, password = await self._calendars.caldav_credentials(
                owner_id, calendar.id
            )
            async with self._connector(url, username, password) as remote:
                await remote.delete(event.remote_href, event.remote_etag)
        await self._calendars.delete_event(owner_id, event_id)

    async def _apply_remote(
        self,
        owner_id: str,
        calendar_id: str,
        remote: RemoteListing,
    ) -> SyncResult:
        """Merge the server's objects in, then drop local events the server no longer has,
        unless the listing was truncated. An object whose etag matches the recorded one is
        not re-parsed."""
        created = updated = skipped = 0
        seen_uids: set[str] = set()
        unreadable = False

        for document, href, etag in remote.objects:
            try:
                entries = parse_ics(document)
            except ValueError:
                logger.warning("calendar: unreadable remote object %s", href, exc_info=True)
                skipped += 1
                unreadable = True
                continue
            for entry in entries:
                if entry.uid is None:
                    skipped += 1
                    continue
                seen_uids.add(entry.uid)
                existing = await self._calendars.find_by_uid(owner_id, calendar_id, entry.uid)
                if existing is not None and etag is not None and existing.remote_etag == etag:
                    continue
                try:
                    if existing is None:
                        _ = await self._calendars.create_event(
                            owner_id,
                            calendar_id,
                            title=entry.title,
                            starts_at=entry.starts_at,
                            ends_at=entry.ends_at,
                            timezone=entry.timezone,
                            all_day=entry.all_day,
                            description=entry.description,
                            location=entry.location,
                            rrule=entry.rrule,
                            exdates=entry.exdates,
                            uid=entry.uid,
                            remote_href=href,
                            remote_etag=etag,
                        )
                        created += 1
                    else:
                        _ = await self._calendars.update_event(
                            owner_id,
                            existing.id,
                            title=entry.title,
                            starts_at=entry.starts_at,
                            ends_at=entry.ends_at,
                            timezone=entry.timezone,
                            all_day=entry.all_day,
                            description=entry.description or "",
                            location=entry.location or "",
                            rrule=entry.rrule,
                            clear_rrule=entry.rrule is None,
                            exdates=entry.exdates,
                            remote_href=href,
                            remote_etag=etag,
                        )
                        updated += 1
                except ValueError:
                    logger.warning("calendar: remote event rejected locally", exc_info=True)
                    skipped += 1

        if remote.truncated or unreadable:
            # A UID the listing didn't reveal may still be on the server, so no local
            # event can be judged gone; skip the vanished pass whole.
            logger.warning(
                "calendar: the remote listing was %s, so no local event was removed this sync",
                f"cut at {MAX_REMOTE_OBJECTS} objects" if remote.truncated else "partly unreadable",
            )
            removed = 0
        else:
            removed = await self._remove_vanished(owner_id, calendar_id, seen_uids)
        return SyncResult(
            pulled_created=created,
            pulled_updated=updated,
            removed_locally=removed,
            skipped=skipped,
        )

    async def _remove_vanished(self, owner_id: str, calendar_id: str, seen_uids: set[str]) -> int:
        """Delete local events that came from this server and are no longer on it. An event
        with no ``remote_href`` was never pushed, so it is left alone."""
        removed = 0
        for event in await self._calendars.list_events(owner_id, calendar_id):
            if event.remote_href and event.uid not in seen_uids:
                await self._calendars.delete_event(owner_id, event.id)
                removed += 1
        return removed

    async def _push_local(
        self,
        owner_id: str,
        calendar_id: str,
        remote: RemoteCalendar,
        result: SyncResult,
    ) -> SyncResult:
        """Upload local events the server has never seen, and record where they landed so
        the next sync doesn't push them twice. One refused upload doesn't stop the rest; an
        unreachable server does."""
        pushed = 0
        for event in await self._calendars.list_events(owner_id, calendar_id):
            if event.remote_href:
                continue
            try:
                href, etag = await remote.put(event.uid, export_ics([event]).decode())
            except DavRefused:
                logger.warning("calendar: remote refused an event during push", exc_info=True)
                continue
            _ = await self._calendars.update_event(
                owner_id, event.id, remote_href=href, remote_etag=etag
            )
            pushed += 1
        return replace(result, pushed=pushed)
