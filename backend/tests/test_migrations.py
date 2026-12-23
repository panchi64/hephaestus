"""Schema is brought to head by Alembic on startup (no manual step)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import cast

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect, text
from sqlmodel import Session, select

from core.db import ALEMBIC_INI, make_engine
from core.exceptions import SchemaMigrationError
from models.calendar import Calendar, CalendarEvent, CalendarOverride

# The rest of the suite gets a cached copy of the schema instead of replaying the chain
# (see `_schema`). These tests are *about* the chain, so they take the real one.
from ._schema import real_init_db as init_db


def _head_revision() -> str:
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    head = script.get_current_head()
    assert head is not None
    return head


def test_init_db_creates_all_tables_at_head():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)

    tables = set(inspect(engine).get_table_names())
    # Every model's table, plus Alembic's own version bookkeeping.
    assert {"conversations", "messages", "model_endpoints", "model_roles"} <= tables
    assert "alembic_version" in tables


def test_init_db_stamps_the_head_revision():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)

    with Session(engine) as session:
        stamped = cast(
            str,
            session.connection()
            .execute(text("SELECT version_num FROM alembic_version"))
            .scalar_one(),
        )
    assert stamped == _head_revision()


def test_init_db_is_idempotent():
    # Re-running against an already-migrated DB is a no-op, not an error — the
    # startup path runs unconditionally every boot.
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    init_db(engine)
    assert "conversations" in set(inspect(engine).get_table_names())


def test_init_db_reports_orphaned_revision():
    # A dev DB left stamped at a deleted/regenerated migration can't be traced to
    # head; the guard surfaces the DB's revision and the head, not a raw traceback.
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    with Session(engine) as session:
        _ = session.connection().execute(
            text("UPDATE alembic_version SET version_num = 'deadbeef0000'")
        )
        session.commit()

    with pytest.raises(SchemaMigrationError) as exc_info:
        init_db(engine)
    message = str(exc_info.value)
    assert "deadbeef0000" in message  # the orphaned stamp, surfaced verbatim
    assert _head_revision() in message


def test_init_db_reports_schema_drift():
    # Stamp claims head, but a table physically lacks a column the model declares —
    # the `no such column` class. Caught at boot with the table/column named.
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    with Session(engine) as session:
        _ = session.connection().execute(text("ALTER TABLE uploads DROP COLUMN note"))
        session.commit()

    with pytest.raises(SchemaMigrationError) as exc_info:
        init_db(engine)
    message = str(exc_info.value)
    assert "uploads" in message
    assert "note" in message


_ROWS = [
    ("/a/CLAUDE.md", "aa", "2026-11-20 00:00:00"),
    ("/b/CLAUDE.md", "bb", "2026-11-21 00:00:00"),
]


def _standing_changes(engine: Engine, *, key: str, stamp: str | None = None) -> None:
    """Recreate ``standing_changes`` with ``key`` and two rows, optionally re-stamped."""
    with Session(engine) as session:
        connection = session.connection()
        _ = connection.exec_driver_sql("DROP TABLE standing_changes")
        _ = connection.exec_driver_sql(
            "CREATE TABLE standing_changes (host_path VARCHAR NOT NULL, "
            + "sha256 VARCHAR NOT NULL, changed_at DATETIME NOT NULL, "
            + f"PRIMARY KEY ({key}))"
        )
        for row in _ROWS:
            _ = connection.exec_driver_sql("INSERT INTO standing_changes VALUES (?, ?, ?)", row)
        if stamp is not None:
            _ = connection.execute(
                text("UPDATE alembic_version SET version_num = :stamp"), {"stamp": stamp}
            )
        session.commit()


def _standing_rows(engine: Engine) -> list[tuple[str, str]]:
    with Session(engine) as session:
        rows = session.connection().exec_driver_sql(
            "SELECT host_path, sha256 FROM standing_changes ORDER BY host_path"
        )
        return [(cast(str, row[0]), cast(str, row[1])) for row in rows]


def _standing_key(engine: Engine) -> list[str]:
    return sorted(inspect(engine).get_pk_constraint("standing_changes")["constrained_columns"])


@pytest.mark.parametrize("key", ["host_path", "host_path, sha256"])
def test_a_standing_changes_key_is_made_whole_at_startup(key: str):
    # Revision 08512e6b54d2 could be stamped while its body was still empty, leaving the
    # single-column key; the revision after it repairs that and leaves a sound table alone.
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    _standing_changes(engine, key=key, stamp="08512e6b54d2")

    init_db(engine)

    assert _standing_key(engine) == ["host_path", "sha256"]
    assert _standing_rows(engine) == [(path, sha) for path, sha, _ in _ROWS]


@pytest.mark.parametrize("restamped", [True, False])
def test_events_from_before_changed_dates_are_kept_and_read_again(restamped: bool):
    """The changed dates of a synced series were never stored, so its server's copy must count
    as unread, though the event stays as it is."""
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    at = datetime(2026, 6, 1, 9, tzinfo=UTC)
    with Session(engine) as session:
        session.add(Calendar(id="c", owner_id="o", name_enc="x"))
        session.flush()
        session.add(
            CalendarEvent(
                id="e",
                owner_id="o",
                calendar_id="c",
                title_enc="sealed",
                starts_at=at,
                ends_at=at,
                exdates=["2026-06-02T09:00:00+00:00"],
                remote_href="https://dav/e.ics",
                remote_exdates=["2026-06-02T09:00:00+00:00"],
            )
        )
        session.flush()
        connection = session.connection()
        if not restamped:
            _ = connection.exec_driver_sql("DROP TABLE calendar_overrides")
            for added in ("unsure_href", "changed_dates_read"):
                _ = connection.exec_driver_sql(f"ALTER TABLE calendar_events DROP COLUMN {added}")
        _ = connection.exec_driver_sql("UPDATE alembic_version SET version_num = 'c4e1a97d3b52'")
        session.commit()

    init_db(engine)

    with Session(engine) as session:
        event = session.get_one(CalendarEvent, "e")
        assert (event.title_enc, event.exdates) == ("sealed", ["2026-06-02T09:00:00+00:00"])
        assert (event.remote_href, event.remote_exdates) == ("https://dav/e.ics", event.exdates)
        assert (event.unsure_href, event.changed_dates_read) == (None, False)
        assert session.exec(select(CalendarOverride)).all() == []


def test_init_db_reports_a_primary_key_that_differs_from_the_models():
    # Stamped at head, nothing re-runs to repair the key; the drift check refuses the boot.
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    _standing_changes(engine, key="host_path")

    with pytest.raises(SchemaMigrationError) as exc_info:
        init_db(engine)
    message = str(exc_info.value)
    assert "standing_changes" in message
    assert "primary key (host_path)" in message
    assert "(host_path, sha256)" in message
    assert _head_revision() in message
