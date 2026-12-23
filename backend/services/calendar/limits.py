"""The moments the calendar can hold. Any other is a :class:`ValueError` where it comes in, so one
event can't fail every read of the calendar it is on. How much it may repeat is in `rules.py`.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, date, datetime

from core.serde import as_utc

# Room on both sides for a moment on any zone's clock, and for years written in four digits.
FIRST_YEAR, LAST_YEAR = 1000, 9998
#: The end of an event that ends later than the calendar goes.
LAST_DAY = datetime(LAST_YEAR, 12, 31, tzinfo=UTC)


@contextmanager
def reading(what: str) -> Generator[None]:
    """Turn whatever a library raises for content it can't take into a :class:`ValueError`."""
    try:
        yield
    except ValueError:
        raise
    except (TypeError, AttributeError, LookupError, ArithmeticError, RecursionError) as exc:
        raise ValueError(f"{what} can't be read") from exc


def require_year[T: date](moment: T) -> T:
    if not FIRST_YEAR <= moment.year <= LAST_YEAR:
        raise ValueError(f"the year {moment.year} is outside the calendar")
    return moment


def calendar_instant(moment: datetime) -> datetime:
    """A moment in UTC. Raises :class:`ValueError` for one the calendar can't hold."""
    return require_year(as_utc(require_year(moment)))
