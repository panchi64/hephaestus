"""The stored rows of the dates changed on their own, sealed like the events they belong to."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import ColumnElement
from sqlmodel import Session, col, select

from core.serde import as_utc
from core.vault import Vault
from models.calendar import CalendarEvent, CalendarOverride
from services.calendar.overrides import in_order
from services.calendar.views import Override


class OverrideRows:
    def __init__(self, vault: Vault) -> None:
        self._vault: Vault = vault

    def read(
        self, session: Session, *of_events: ColumnElement[bool]
    ) -> dict[str, tuple[Override, ...]]:
        """The changed dates of the events that match, by event id."""
        rows = session.exec(
            select(CalendarOverride).where(
                col(CalendarOverride.event_id).in_(select(CalendarEvent.id).where(*of_events))
            )
        ).all()
        found: dict[str, list[Override]] = defaultdict(list)
        for row in rows:
            found[row.event_id].append(self._opened(row))
        return {event_id: in_order(overrides) for event_id, overrides in found.items()}

    def of(self, session: Session, event_id: str) -> tuple[Override, ...]:
        return self.read(session, col(CalendarEvent.id) == event_id).get(event_id, ())

    def replace(self, session: Session, event_id: str, overrides: Iterable[Override]) -> None:
        """Make these the event's changed dates."""
        wanted = in_order(overrides)
        if self.of(session, event_id) == wanted:
            return
        self.delete(session, event_id)
        session.add_all(
            CalendarOverride(
                event_id=event_id,
                original_start=each.original_start,
                title_enc=self._vault.encrypt_str(each.title),
                description_enc=self._sealed(each.description),
                location_enc=self._sealed(each.location),
                starts_at=each.starts_at,
                ends_at=each.ends_at,
                timezone=each.timezone,
                all_day=each.all_day,
            )
            for each in wanted
        )
        session.flush()

    @staticmethod
    def delete(session: Session, event_id: str) -> None:
        for row in session.exec(
            select(CalendarOverride).where(CalendarOverride.event_id == event_id)
        ).all():
            session.delete(row)
        # Before any row that takes the place of one of these: a date can be held only once.
        session.flush()

    def _opened(self, row: CalendarOverride) -> Override:
        return Override(
            original_start=as_utc(row.original_start),
            title=self._vault.decrypt_str(row.title_enc),
            description=self._open(row.description_enc),
            location=self._open(row.location_enc),
            starts_at=as_utc(row.starts_at),
            ends_at=as_utc(row.ends_at),
            timezone=row.timezone,
            all_day=row.all_day,
        )

    def _sealed(self, value: str | None) -> str | None:
        return self._vault.encrypt_str(value) if value else None

    def _open(self, token: str | None) -> str | None:
        return self._vault.decrypt_str(token) if token else None
