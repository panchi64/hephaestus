"""Which time zone a calendar document means.

A document names its zones freely and may define them itself (``VTIMEZONE``). The store, and the
expansion of a series, need an IANA zone, so a defined zone is taken for the one its name stands
for (``Romance Standard Time`` is ``Europe/Paris``), but only while the two keep the same time.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import MAXYEAR, datetime, timedelta, tzinfo
from functools import lru_cache
from hashlib import sha256
from typing import override
from zoneinfo import ZoneInfo

from icalendar import Timezone
from icalendar.prop import vDDDTypes
from icalendar.timezone import tzp
from icalendar.timezone.windows_to_olson import WINDOWS_TO_OLSON
from icalendar.timezone.zoneinfo import ZONEINFO

from services.calendar.limits import reading
from services.calendar.recurrence import parse_zone
from services.calendar.rules import require_zone_rules

_MAX_DEFINITIONS = 64


class _Definitions(ZONEINFO):
    """The parser's source of zones, building each definition once: working out its offsets is
    slow, and the documents of one calendar repeat it."""

    def __init__(self) -> None:
        super().__init__()
        self._built: dict[bytes, tzinfo] = {}

    @override
    def timezone(self, name: str) -> tzinfo | None:
        try:
            return parse_zone(name) if name else None
        except ValueError:
            return None

    @override
    def create_timezone(self, tz: Timezone) -> tzinfo:
        text = tz.to_ical()
        definition = sha256(text).digest()
        if definition not in self._built:
            if len(self._built) >= _MAX_DEFINITIONS:
                self._built.clear()
            try:
                with reading("a time zone"):
                    require_zone_rules(text.decode("utf-8", "replace"))
                    self._built[definition] = super().create_timezone(tz)
            except ValueError as exc:
                self._built[definition] = _Unreadable(str(exc))
        return self._built[definition]


class _Unreadable(tzinfo):
    """A zone whose definition can't be used, so that only the events in it are unread."""

    def __init__(self, reason: str) -> None:
        super().__init__()
        self._reason: str = reason

    @override
    def utcoffset(self, dt: datetime | None, /) -> timedelta | None:
        raise ValueError(self._reason)

    @override
    def dst(self, dt: datetime | None, /) -> timedelta | None:
        raise ValueError(self._reason)

    @override
    def tzname(self, dt: datetime | None, /) -> str:
        return "unreadable"


_definitions = _Definitions()


def forget_names() -> None:
    """Make the parser forget the zones that documents defined. It keeps them by name for the
    whole process, so without this one document's zone would be read into the next."""
    tzp.use(_definitions)


def named_zone(prop: object, moment: datetime) -> ZoneInfo | None:
    """The IANA zone of a date-time, or ``None`` when it has no zone or one that only its
    document defines."""
    zone = moment.tzinfo
    if zone is None or isinstance(zone, ZoneInfo):
        return zone
    tzid = prop.params.get("TZID") if isinstance(prop, vDDDTypes) else None
    for name in _meanings(str(tzid or "")):
        try:
            known = parse_zone(name)
        except ValueError:
            continue
        if _agree(known, zone, moment.year):
            return known
    return None


def _meanings(tzid: str) -> Iterator[str]:
    """The names a ``TZID`` may stand for: itself, the IANA name for one of Windows', and the
    end of a globally unique one, as in ``/vendor.example/Europe/Berlin``."""
    cleaned = tzid.strip("/")
    if cleaned in WINDOWS_TO_OLSON:
        yield WINDOWS_TO_OLSON[cleaned]
    parts = cleaned.split("/")
    for start in range(len(parts)):
        if name := "/".join(parts[start:]):
            yield name


@lru_cache(maxsize=256)
def _agree(known: ZoneInfo, defined: tzinfo, year: int) -> bool:
    """Whether two zones have the same offset on every day of a year."""
    if year >= MAXYEAR:
        return False
    noon = datetime(year, 1, 1, 12)
    days = (noon + timedelta(days=day) for day in range(366))
    return all(known.utcoffset(day) == defined.utcoffset(day) for day in days)
