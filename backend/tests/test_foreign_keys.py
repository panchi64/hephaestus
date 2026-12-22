"""Deletions keep taking a row's dependents along after a restart, and a start isn't refused
over rows an earlier one left behind."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlmodel import Session, select

from core.db import make_engine
from core.exceptions import SchemaMigrationError
from core.foreign_keys import foreign_keys_off
from models.calendar import Calendar, CalendarEvent, CalendarOverride

from ._schema import real_init_db as init_db

_AT = datetime(2026, 6, 9, 9, tzinfo=UTC)


def _restarted(path: Path) -> Engine:
    engine = make_engine(f"sqlite:///{path}")
    init_db(engine)
    return engine


def _enforced(engine: Engine) -> list[object]:
    """The switch as every connection of a small pool has it, the migration's own included."""
    connections = [engine.connect() for _ in range(3)]
    try:
        return [c.exec_driver_sql("PRAGMA foreign_keys").scalar_one() for c in connections]
    finally:
        for connection in connections:
            connection.close()


def _series(engine: Engine) -> None:
    with Session(engine) as session:
        session.add(Calendar(id="cal", owner_id="operator", name_enc="x"))
        session.flush()
        session.add(
            CalendarEvent(
                id="event",
                owner_id="operator",
                calendar_id="cal",
                uid="uid",
                title_enc="x",
                starts_at=_AT,
                ends_at=_AT,
                exdates=[],
            )
        )
        session.flush()
        session.add(
            CalendarOverride(
                id="date",
                event_id="event",
                original_start=_AT,
                title_enc="x",
                starts_at=_AT,
                ends_at=_AT,
                timezone="UTC",
                all_day=False,
            )
        )
        session.commit()


def _without_enforcement(engine: Engine, *statements: str) -> None:
    with engine.connect() as connection:
        connection.rollback()
        cursor = connection.connection.cursor()
        cursor.execute("PRAGMA foreign_keys=OFF")
        for statement in statements:
            cursor.execute(statement)
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def test_every_connection_enforces_foreign_keys_after_each_start(tmp_path: Path) -> None:
    for _ in ("created", "restarted", "restarted again"):
        engine = _restarted(tmp_path / "app.db")
        assert _enforced(engine) == [1, 1, 1]
        engine.dispose()


def test_a_start_finishes_the_deletions_an_earlier_one_left_half_done(tmp_path: Path) -> None:
    engine = _restarted(tmp_path / "app.db")
    _series(engine)
    _without_enforcement(engine, "DELETE FROM calendars")
    engine.dispose()

    engine = _restarted(tmp_path / "app.db")
    with Session(engine) as session:
        assert session.exec(select(CalendarEvent)).all() == []
        assert session.exec(select(CalendarOverride)).all() == []
    assert _enforced(engine) == [1, 1, 1]


def test_an_orphan_no_deletion_takes_along_is_kept_and_does_not_stop_a_start(
    tmp_path: Path,
) -> None:
    schema = "CREATE TABLE kept (id INTEGER PRIMARY KEY, of TEXT REFERENCES calendars(id))"
    engine = _restarted(tmp_path / "app.db")
    _without_enforcement(engine, schema, "INSERT INTO kept VALUES (1, 'gone')")
    engine.dispose()

    engine = _restarted(tmp_path / "app.db")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM kept")).scalar_one() == 1


def test_a_migration_that_orphans_a_row_is_refused(tmp_path: Path) -> None:
    engine = _restarted(tmp_path / "app.db")
    _series(engine)
    with (
        engine.connect() as connection,
        pytest.raises(SchemaMigrationError, match="calendar_events without calendars"),
        foreign_keys_off(connection),
    ):
        _ = connection.execute(text("DELETE FROM calendars"))
    assert _enforced(engine) == [1, 1, 1]
