"""Deletions keep taking a row's dependents along after a restart, and a start isn't refused
over rows an earlier one left behind."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, insert, text
from sqlmodel import Session, select

from core.db import ALEMBIC_INI, make_engine
from core.exceptions import SchemaMigrationError
from core.foreign_keys import foreign_keys_off
from models.calendar import Calendar, CalendarEvent, CalendarOverride
from plugins.mail.models import MailAccount, MailDraft, MailMessage

from ._schema import init_db_at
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


@pytest.mark.parametrize("schema", ["b7d20f9c6e14", "head"])
def test_a_start_keeps_a_written_draft_whose_message_is_gone(tmp_path: Path, schema: str) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    init_db_at(engine, schema)
    with Session(engine) as session:
        # Accounts and messages name their columns, since the older schema lacks the newest ones.
        account = insert(MailAccount).values(
            id="account",
            owner_id="operator",
            name="x",
            address_enc="x",
            provider="imap",
            auth_kind="password",
            config={},
            enabled=True,
            created_at=_AT,
            updated_at=_AT,
        )
        _ = session.connection().execute(account)
        for draft in ("manual", "suggested"):
            message = insert(MailMessage).values(
                id=f"to-{draft}",
                owner_id="operator",
                account_id="account",
                folder="INBOX",
                uid=draft,
                from_address_enc="x",
                received_at=_AT,
                seen=False,
                flagged=False,
                has_attachments=False,
                urgency="normal",
                spam=False,
                tags=[],
                cached_at=_AT,
            )
            _ = session.connection().execute(message)
            answer = MailDraft(
                id=draft,
                owner_id="operator",
                account_id="account",
                in_reply_to_id=f"to-{draft}",
                kind=draft,
                body_enc="words",
            )
            session.add(answer)
        session.commit()
    _without_enforcement(engine, "DELETE FROM mail_messages")
    engine.dispose()

    engine = _restarted(tmp_path / "app.db")
    with Session(engine) as session:
        written = session.get_one(MailDraft, "manual")
        assert (written.in_reply_to_id, written.body_enc) == (None, "words")
        if schema != "head":
            # Under the key's rule there, a suggested reply went with its message.
            assert session.get(MailDraft, "suggested") is None
    assert _enforced(engine) == [1, 1, 1]


def _due(folder: Path, monkeypatch: pytest.MonkeyPatch, *statements: str) -> None:
    """Make a chain of migrations due after the present ones, each creating a table and then
    running one of ``statements``."""
    real = ALEMBIC_INI.parent / "migrations"
    folder.mkdir(exist_ok=True)
    head = ScriptDirectory(str(real)).get_current_head()
    for number, statement in enumerate(statements):
        _ = (folder / f"due{number}.py").write_text(
            f"from alembic import op\nrevision = 'due{number}'\ndown_revision = {head!r}\n"
            + "branch_labels = depends_on = None\n"
            + f"def upgrade():\n    op.execute('CREATE TABLE due{number} (id INTEGER)')\n"
            + f"    op.execute({statement!r})\n"
        )
        head = f"due{number}"
    ini = folder / "alembic.ini"
    _ = ini.write_text(
        f"[alembic]\nscript_location = {real}\npath_separator = newline\n"
        + f"version_locations = {real / 'versions'}\n    {folder}\n"
    )
    monkeypatch.setattr("core.db.ALEMBIC_INI", ini)


def _dump(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as connection:
        return list(connection.iterdump())


@pytest.mark.parametrize("failing", [0, 1, 2])
@pytest.mark.parametrize("statement", ["DELETE FROM calendars", "INSERT INTO nowhere VALUES (1)"])
def test_a_refused_migration_leaves_the_database_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: int, statement: str
) -> None:
    path = tmp_path / "app.db"
    engine = _restarted(path)
    _series(engine)
    engine.dispose()
    before = _dump(path)

    statements = ["UPDATE calendars SET tone = 'warn'"] * 3
    statements[failing] = statement
    _due(tmp_path / "due", monkeypatch, *statements)
    # The next start meets the same migrations, and must not take the rows for its own to delete.
    for _ in range(2):
        with pytest.raises(SchemaMigrationError):
            _ = _restarted(path)
        assert _dump(path) == before

    _due(tmp_path / "due", monkeypatch, *["UPDATE calendars SET tone = 'warn'"] * 3)
    engine = _restarted(path)
    with Session(engine) as session:
        assert session.get_one(Calendar, "cal").tone == "warn"
        assert session.get(CalendarOverride, "date") is not None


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
