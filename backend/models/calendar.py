"""Calendar schema (`CAL-1..3`) — calendars, their events, and the dates changed on their own.

A **`Calendar`** is a container the operator owns; it may be purely local
or bound to a remote CalDAV collection (`CAL-2`), in which case it carries that server's
URL plus sealed credentials. A **`CalendarEvent`** is one entry on it, and a
**`CalendarOverride`** one date of a repeating event that differs from the rest.

At-rest posture mirrors the rest of the app: the operator's own words — `title`,
`description`, `location`, the calendar's `name`, and the CalDAV username/password — are
sealed under the vault; **structural** fields stay in the clear because the DB has to
order and range-query them (`starts_at`/`ends_at`), match them on sync (`uid`,
`remote_href`), and expand them without decrypting (`rrule`, `timezone`, `all_day`).

## Recurrence is a rule, never rows

A recurring event is **one** row carrying its RFC 5545 ``RRULE`` string; occurrences are
expanded at read time (`services/calendar/recurrence.py`). Materializing occurrences
would make an open-ended rule unbounded and turn every edit into a rewrite of the series.
Per-occurrence deletions ride along as ``exdates`` (an RFC 5545 ``EXDATE`` set). A date
changed on its own is a row of its own, since it carries content; only those that someone
changed are ever stored.

## Time zones are stored beside the instants, not folded into them

``starts_at``/``ends_at`` are UTC instants; ``timezone`` is the event's IANA zone. Both
are needed: the instant orders the event globally, and the zone is what a recurrence must
be expanded in, so a daily 09:00 meeting stays at 09:00 local **across a DST boundary**
rather than sliding an hour. An **all-day** event (``all_day``) is a *date* range, not an
instant range — it is stored as UTC midnights with an exclusive end (the RFC 5545
``DTEND`` convention for ``DATE`` values) and must never be zone-converted, so the 9th
is the 9th in Madrid and in Los Angeles alike.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import ClassVar
from zoneinfo import ZoneInfo

from sqlalchemy import JSON, Column, ForeignKey, String
from sqlmodel import Field, UniqueConstraint

from core.timezone import local_zone_key
from models._backup import BackupRef, BackupSpec
from models._fields import new_id, utcnow
from models._table import Table, TableArgs


def _default_timezone() -> str:
    """The operator's own zone, so "3pm" from an agent told the local time means 3pm here.

    Validated against the tz database: a `TZ` holding a POSIX rule string or a bare offset
    falls back to UTC rather than reaching a caller that constructs a `ZoneInfo` from it.
    """
    key = local_zone_key()
    try:
        _ = ZoneInfo(key)
    except KeyError, ValueError, OSError:
        return "UTC"
    return key


#: The default IANA zone for an event whose creator named none.
DEFAULT_TIMEZONE = _default_timezone()

#: The zone for a timestamp that genuinely *is* UTC: an all-day date (RFC 5545 dates are
#: days, not instants) and an imported event whose file named no zone we could read.
UTC_TIMEZONE = "UTC"


#: The ``remote_href`` of an event that came from a server its calendar isn't linked to any
#: more. Unlike null, it keeps a sync from uploading the event to the calendar's next server.
LEFT_BEHIND = ""


def new_uid() -> str:
    """A fresh iCalendar ``UID``. Globally unique and stable for the life of the event —
    it is the identity ICS export/import and CalDAV sync all match on, which is why it is
    minted here rather than derived from the row id at export time."""
    return f"{uuid.uuid4().hex}@hephaestus"


class Calendar(Table, table=True):
    __tablename__: ClassVar[str] = "calendars"
    # Two calendars on one CalDAV collection would each push their own events to it, so the
    # collection alone identifies one. The name counts only together with it: a local
    # calendar merged into a synced one of the same name would be uploaded.
    __backup__: ClassVar[BackupSpec] = BackupSpec(
        section="calendar",
        natural_key=("name_enc", "caldav_url"),
        alternate_keys=(("caldav_url",),),
    )

    id: str = Field(default_factory=new_id, primary_key=True)
    owner_id: str = Field(index=True)

    # AEAD ciphertext — the operator's own label for this calendar.
    name_enc: str
    # Presentation accent (`nominal`/`info`/`warn`/`alert`) — a display hint, not
    # content, so it stays in the clear like a document's `doc_type`.
    tone: str = Field(default="nominal")

    # --- remote sync (`CAL-2`) ---
    # The CalDAV collection URL. Structural and SSRF-checked on every use, so it is
    # stored in the clear; the credentials that reach it are not.
    caldav_url: str | None = Field(default=None)
    caldav_username_enc: str | None = Field(default=None)
    caldav_password_enc: str | None = Field(default=None)
    # A remote calendar the server marks read-only: sync pulls, never pushes.
    read_only: bool = Field(default=False)
    last_synced_at: datetime | None = Field(default=None)

    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class CalendarEvent(Table, table=True):
    __tablename__: ClassVar[str] = "calendar_events"
    # Keyed as sync matches events. `remote_href` travels too: without it the next sync
    # would upload again an event that has since been deleted on the server.
    __backup__: ClassVar[BackupSpec] = BackupSpec(
        section="calendar", natural_key=("calendar_id", "uid"), order=1
    )

    id: str = Field(default_factory=new_id, primary_key=True)
    owner_id: str = Field(index=True)
    # Cascades: an event has no meaning without its calendar (the same posture
    # `TaskRun` takes toward its task).
    calendar_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("calendars.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )
    )
    # The iCalendar identity. In the clear and indexed — ICS import and CalDAV sync
    # both match an incoming entry to an existing row by it.
    uid: str = Field(default_factory=new_uid, index=True)

    # AEAD ciphertext — the operator's own content.
    title_enc: str
    description_enc: str | None = Field(default=None)
    location_enc: str | None = Field(default=None)

    # Structural, in the clear: the DB ranges over these to answer "what is on this
    # week", and the recurrence expander reads them without touching the vault.
    starts_at: datetime = Field(index=True)
    ends_at: datetime = Field(index=True)
    timezone: str = Field(default=DEFAULT_TIMEZONE)
    all_day: bool = Field(default=False)

    # The RFC 5545 recurrence rule (e.g. `FREQ=WEEKLY;BYDAY=MO,WE`), without the
    # `RRULE:` prefix. Null ⇒ a single occurrence.
    rrule: str | None = Field(default=None)
    # Occurrences the operator deleted out of a series — RFC 5545 `EXDATE`, held as
    # ISO-8601 UTC instants (dates at UTC midnight for an all-day series).
    exdates: list[str] = Field(sa_column=Column(JSON, nullable=False, default=list))

    # --- remote sync bookkeeping (`CAL-2`) ---
    # Where this event lives on the CalDAV server, and the server's version stamp for
    # it. Both null for a purely local event. See `LEFT_BEHIND` for an empty href.
    remote_href: str | None = Field(default=None)
    remote_etag: str | None = Field(default=None)
    # The `exdates` the server's copy had at the last sync, in the same form. What
    # `exdates` holds beyond them was cancelled only here. Null ⇒ not recorded.
    remote_exdates: list[str] | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    # Whether the changed dates of the server's copy were ever read. False is what an event from
    # a backup without this column gets, and makes the next sync read them from an unchanged copy.
    changed_dates_read: bool = Field(default=False)
    # Where a copy may be though `remote_href` is null: a write to the server ended without an
    # answer. The next change to the event finds out before it is made.
    unsure_href: str | None = Field(default=None)

    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class CalendarOverride(Table, table=True):
    """One date of a series that was changed on its own (RFC 5545 ``RECURRENCE-ID``)."""

    __tablename__: ClassVar[str] = "calendar_overrides"
    __table_args__: ClassVar[TableArgs] = (
        UniqueConstraint("event_id", "original_start", name="uq_calendar_overrides_date"),
    )
    __backup__: ClassVar[BackupSpec] = BackupSpec(
        section="calendar", order=2, part_of=BackupRef("event_id", "CalendarEvent")
    )

    id: str = Field(default_factory=new_id, primary_key=True)
    event_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("calendar_events.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )
    )
    # The start of the occurrence it stands in for, in the form of the event's `exdates`.
    original_start: datetime

    # AEAD ciphertext, as the event's own.
    title_enc: str
    description_enc: str | None = Field(default=None)
    location_enc: str | None = Field(default=None)

    # When the date is now, which can be outside the series' own span.
    starts_at: datetime = Field(index=True)
    ends_at: datetime = Field(index=True)
    timezone: str = Field(default=DEFAULT_TIMEZONE)
    all_day: bool = Field(default=False)
