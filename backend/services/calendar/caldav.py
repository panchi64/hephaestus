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
(`MAX_REMOTE_OBJECTS`). A series' cancelled dates are the exception to "remote wins": the
server decides the dates it has carried, and one cancelled only here stays cancelled
(`cancellations.merge_server_cancellations`).

An event that came from a server the calendar was linked to before is never written to the
present one (`models.calendar.LEFT_BEHIND`). It stays here, except on a read-only calendar,
which only mirrors its server.

A sync never changes or deletes what is on the server: telling a deleted row from one never
created needs a tombstone the schema doesn't carry, and guessing would delete the operator's
data off a server shared with other clients. The operator's own changes do (`event_changes.py`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from core.exceptions import SSRFError
from models.calendar import LEFT_BEHIND, UTC_TIMEZONE
from services.calendar.dav import DavError, DavFailed, DavRefused, RemoteListing
from services.calendar.event_changes import EventChanges
from services.calendar.ics import ParsedEvent, export_ics, read_ics
from services.calendar.recurrence import canonical_rrule
from services.calendar.remote import RemoteCalendar, holds, surely_not_made
from services.calendar.service import EventView, ServerCopy

logger = logging.getLogger(__name__)

# A collection larger than this is synced only up to the cap, and nothing is removed
# locally that pass.
MAX_REMOTE_OBJECTS = 5000


@dataclass(frozen=True)
class SyncResult:
    """What one reconcile did, in the operator's terms."""

    pulled_created: int = 0
    pulled_updated: int = 0
    pushed: int = 0
    removed_locally: int = 0
    skipped: int = 0


class CalDavSync(EventChanges):
    """Reconciles one calendar against its remote collection, and changes events in both."""

    async def sync(self, owner_id: str, calendar_id: str) -> SyncResult:
        """Pull the remote collection into the local calendar, then push anything local
        that has never been uploaded. Raises :class:`ValueError` when the calendar isn't
        bound to a server, `CalendarBusy` when it is being changed or synced already, and
        :class:`core.exceptions.SSRFError` when its URL resolves somewhere the system refuses
        to reach."""

        async def work() -> SyncResult:
            calendar = await self._calendars.get_calendar(owner_id, calendar_id)
            async with await self._remotes.opened(owner_id, calendar_id) as remote:
                listing = await remote.objects(MAX_REMOTE_OBJECTS)
                result = await self._apply_remote(
                    owner_id, calendar_id, listing, mirror=calendar.read_only
                )
                if not calendar.read_only:
                    result = await self._push_local(owner_id, calendar_id, remote, result)
            await self._calendars.mark_synced(owner_id, calendar_id)
            return result

        return await self._calendars.writes.run([calendar_id], work)

    async def _apply_remote(
        self, owner_id: str, calendar_id: str, remote: RemoteListing, *, mirror: bool
    ) -> SyncResult:
        """Merge the server's objects in, then drop local events the server no longer has,
        unless the listing was truncated. An object whose etag matches the recorded one is
        not stored again."""
        created = updated = 0
        skipped = len(remote.withheld)
        seen_uids: set[str] = set()
        unreadable = False

        for document, href, etag in remote.objects:
            try:
                read = read_ics(document)
            except ValueError:
                logger.warning("calendar: unreadable remote object %s", href, exc_info=True)
                skipped += 1
                unreadable = True
                continue
            skipped += len(read.unread)
            # Still on the server, so a copy of it here isn't gone.
            seen_uids.update(uid for uid in read.unread if uid is not None)
            unreadable = unreadable or None in read.unread
            for entry in read.events:
                if entry.uid is None:
                    skipped += 1
                    continue
                seen_uids.add(entry.uid)
                existing = await self._calendars.find_by_uid(owner_id, calendar_id, entry.uid)
                if (
                    existing is not None
                    and etag is not None
                    and (existing.remote_etag, existing.remote_href) == (etag, href)
                ):
                    await self._complete(owner_id, existing, entry)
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
                            server=ServerCopy(href, etag, entry.exdates),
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
                "cut short" if remote.truncated else "partly unreadable",
            )
            removed = 0
        else:
            removed = await self._remove_vanished(
                owner_id, calendar_id, seen_uids, set(remote.withheld), mirror=mirror
            )
        return SyncResult(
            pulled_created=created,
            pulled_updated=updated,
            removed_locally=removed,
            skipped=skipped,
        )

    async def _complete(self, owner_id: str, event: EventView, entry: ParsedEvent) -> None:
        """Store what an earlier sync left out of the server's unchanged copy: which dates it
        cancels, and its zone if that was stored as UTC for want of a known name. An event
        moved here since has dates that can't be compared with the server's."""
        rule = canonical_rrule(entry.rrule) if entry.rrule else None
        if (event.starts_at, event.all_day, event.rrule) != (entry.starts_at, entry.all_day, rule):
            return
        misread = event.timezone == UTC_TIMEZONE != entry.timezone
        unrecorded = event.remote_exdates is None and rule is not None
        if misread or (unrecorded and event.timezone == entry.timezone):
            _ = await self._calendars.update_event(
                owner_id,
                event.id,
                timezone=entry.timezone,
                rrule=entry.rrule,
                server=ServerCopy(event.remote_href, event.remote_etag, entry.exdates),
            )

    async def _remove_vanished(
        self,
        owner_id: str,
        calendar_id: str,
        seen_uids: set[str],
        withheld: set[str],
        *,
        mirror: bool,
    ) -> int:
        """Delete local events that came from this server and are no longer on it, and in a
        ``mirror`` those from an earlier server too. An event with no ``remote_href`` was
        never pushed, so it is left alone."""
        removed = 0
        for event in await self._calendars.list_events(owner_id, calendar_id):
            left_behind = mirror and event.remote_href == LEFT_BEHIND
            if event.remote_href in withheld or event.uid in seen_uids:
                continue
            if event.remote_href or left_behind:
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
        """Upload events made here that no server has seen, and record where they landed so
        the next sync doesn't push them twice. One failed upload doesn't stop the rest; an
        unreachable server does."""
        pushed = 0
        for event in await self._calendars.list_events(owner_id, calendar_id):
            if event.remote_href is not None:
                continue
            document = export_ics([event]).decode()
            etag = None
            try:
                href, etag = await remote.put(event.uid, document)
            except DavError as exc:
                href = remote.address_for(event.uid)
                # Left unlinked, a copy that was made would undo later changes made here.
                if surely_not_made(exc) or not await _made(remote, href, document):
                    if not isinstance(exc, DavRefused | DavFailed):
                        raise
                    logger.warning("calendar: remote refused an event during push", exc_info=True)
                    continue
            _ = await self._calendars.update_event(
                owner_id, event.id, server=ServerCopy(href, etag, event.exdates)
            )
            pushed += 1
        return replace(result, pushed=pushed)


async def _made(remote: RemoteCalendar, href: str, document: str) -> bool:
    """Whether an upload that failed is seen to have gone through all the same."""
    try:
        return await holds(remote, href, document)
    except DavError, SSRFError:
        return False
