"""What the calendar hands its callers: decrypted, and free of the database."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict


@dataclass(frozen=True)
class CalendarView:
    """A decrypted calendar (content in the clear to its owner)."""

    id: str
    name: str
    tone: str
    synced: bool
    sync_url: str | None
    read_only: bool
    last_synced_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Override:
    """One date of a series that was changed on its own (RFC 5545 ``RECURRENCE-ID``), whole: it
    holds every field, also those it shares with its series."""

    #: The start of the occurrence it stands in for, which it keeps wherever it is moved.
    original_start: datetime
    title: str
    description: str | None
    location: str | None
    starts_at: datetime
    ends_at: datetime
    timezone: str
    all_day: bool


@dataclass(frozen=True)
class EventView:
    """A decrypted event — the stored *rule*, not an occurrence of it."""

    id: str
    calendar_id: str
    uid: str
    title: str
    description: str | None
    location: str | None
    starts_at: datetime
    ends_at: datetime
    timezone: str
    all_day: bool
    rrule: str | None
    exdates: list[str]
    created_at: datetime
    updated_at: datetime
    # Remote-sync bookkeeping — where this event lives on its CalDAV server and the
    # server's version stamp. Both null for a purely local event; the sync capability
    # reads them to tell "never pushed" from "already there, unchanged".
    remote_href: str | None = None
    remote_etag: str | None = None
    # The cancellations the server had at the last sync, or null when not recorded.
    remote_exdates: list[str] | None = None
    # Where an unlinked event may be on the server all the same (`uploads.py`).
    unsure_href: str | None = None
    # By original start. One whose date is also in `exdates` is cancelled and doesn't show.
    overrides: tuple[Override, ...] = ()
    # Whether `overrides` ever took in what the server's copy says of them.
    changed_dates_read: bool = False

    @property
    def may_be_on_server(self) -> bool:
        return bool(self.remote_href or self.unsure_href)


@dataclass(frozen=True)
class ServerCopy:
    """What to record about an event's copy on its calendar's server, all null for none.

    A null ``etag`` makes the next sync read the copy. A null ``exdates`` leaves the recorded
    cancellations as they are; otherwise the copy's are merged with those made only here.
    """

    href: str | None
    etag: str | None
    exdates: Sequence[str] | None = None


class DateEdit(TypedDict, total=False):
    """A partial edit of one date; a field left out or ``None`` stays as it is.

    An empty ``description`` or ``location`` clears it.
    """

    title: str | None
    starts_at: datetime | None
    ends_at: datetime | None
    timezone: str | None
    all_day: bool | None
    description: str | None
    location: str | None


class EventEdit(DateEdit, total=False):
    """A partial edit of an event, the whole series when it recurs.

    ``clear_rrule`` clears the rule. ``drop_changed_dates`` are the original starts of the dates
    changed on their own that a new schedule may lose; one that would lose another is refused.
    """

    rrule: str | None
    clear_rrule: bool
    drop_changed_dates: Sequence[datetime]


@dataclass(frozen=True)
class OccurrenceView:
    """One dated instance of an event — what a calendar grid actually renders.

    ``original_start`` with the event's id names this instance for as long as the series has it,
    also after it was moved; ``occurrence_id`` is the two as one string. ``changed`` tells one
    changed on its own from one that follows its series, and ``recurring`` tells the UI whether
    "delete" needs to ask *this one or all of them*.
    """

    occurrence_id: str
    event_id: str
    calendar_id: str
    title: str
    description: str | None
    location: str | None
    starts_at: datetime
    ends_at: datetime
    timezone: str
    all_day: bool
    recurring: bool
    rrule: str | None
    original_start: datetime
    changed: bool
