"""core.db engine configuration: the per-connection PRAGMAs `make_engine` installs."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import pytest
from sqlalchemy import Connection, CursorResult, Engine, text
from sqlalchemy.exc import DatabaseError, OperationalError
from sqlmodel import Session

from core.db import (
    BUSY_TIMEOUT_MS,
    LOCK_RETRIES,
    DatabaseKeyError,
    dispose_engine,
    get_owned,
    in_session,
    init_db,
    make_engine,
    read_session,
)
from core.exceptions import NotFoundError
from models.memory import Memory


def _locked() -> OperationalError:
    """SQLite's writer-lock error, as SQLAlchemy wraps it."""
    return OperationalError("UPDATE …", {}, Exception("database is locked"))


def _pragma(connection: Connection, name: str) -> int:
    result: CursorResult[int] = connection.execute(text(f"PRAGMA {name}"))
    return result.scalar_one()


def test_file_backed_connections_get_the_busy_timeout(tmp_path: Path):
    """Without the busy handler a microseconds-long overlap is a hard `database is locked`."""
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    with engine.connect() as connection:
        value = _pragma(connection, "busy_timeout")
    assert value == BUSY_TIMEOUT_MS

    # A fresh connection, since the handler is set per connection rather than per engine.
    engine.dispose()
    with engine.connect() as connection:
        value = _pragma(connection, "busy_timeout")
    assert value == BUSY_TIMEOUT_MS


def test_foreign_keys_are_on_per_connection(tmp_path: Path):
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    with engine.connect() as connection:
        assert _pragma(connection, "foreign_keys") == 1


_KEY = bytes(range(32))


def _write_marker(engine: Engine) -> None:
    with engine.begin() as connection:
        _ = connection.execute(text("CREATE TABLE t (v TEXT)"))
        _ = connection.execute(text("INSERT INTO t VALUES ('PLAINTEXT-MARKER')"))


def test_a_keyed_database_is_ciphertext_on_disk_wal_included(tmp_path: Path):
    path = tmp_path / "app.db"
    engine = make_engine(f"sqlite:///{path}", key=_KEY)
    _write_marker(engine)
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA journal_mode")).scalar_one() == "wal"
        # Read before the checkpoint at dispose, while the row still sits in the WAL.
        files = [p for p in tmp_path.iterdir() if p.name.startswith("app.db")]
        assert any(p.name.endswith("-wal") for p in files)
        for file in files:
            raw = file.read_bytes()
            assert b"PLAINTEXT-MARKER" not in raw and b"CREATE TABLE" not in raw
    engine.dispose()
    assert not path.read_bytes().startswith(b"SQLite format 3\x00")

    reopened = make_engine(f"sqlite:///{path}", key=_KEY)
    with reopened.connect() as connection:
        assert connection.execute(text("SELECT v FROM t")).scalar_one() == "PLAINTEXT-MARKER"


def test_a_wrong_key_raises_database_key_error(tmp_path: Path):
    path = tmp_path / "app.db"
    _write_marker(make_engine(f"sqlite:///{path}", key=_KEY))

    wrong = make_engine(f"sqlite:///{path}", key=bytes(32))
    with pytest.raises(DatabaseKeyError), wrong.connect():
        pass
    unkeyed = make_engine(f"sqlite:///{path}")
    with pytest.raises(DatabaseError), unkeyed.connect() as connection:
        _ = connection.execute(text("SELECT v FROM t"))


def test_temp_storage_stays_in_memory(tmp_path: Path):
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}", key=_KEY)
    with engine.connect() as connection:
        assert _pragma(connection, "temp_store") == 2


def test_an_in_memory_engine_is_closed_only_once_its_session_is_done():
    engine = make_engine("sqlite:///:memory:")
    closing = threading.Thread(target=dispose_engine, args=(engine,))
    with read_session(engine) as session:
        closing.start()
        closing.join(timeout=0.2)
        assert closing.is_alive()
        assert session.connection().exec_driver_sql("SELECT 1").scalar_one() == 1
    closing.join(timeout=5)
    assert not closing.is_alive()


async def test_get_owned_answers_identically_for_missing_and_foreign_rows():
    # Telling "not yours" from "doesn't exist" would confirm that a guessed id is real.
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)

    def insert(session: Session) -> str:
        memory = Memory(owner_id="someone-else", content_enc="x")
        session.add(memory)
        session.flush()
        return memory.id

    foreign_id = await in_session(engine, insert)

    with pytest.raises(NotFoundError) as foreign:
        _ = await get_owned(engine, Memory, foreign_id, "operator", what="memory")
    with pytest.raises(NotFoundError) as missing:
        _ = await get_owned(engine, Memory, "no-such-id", "operator", what="memory")

    assert str(foreign.value) == f"memory {foreign_id!r} not found"
    assert str(missing.value) == "memory 'no-such-id' not found"


async def test_get_owned_returns_the_row_for_its_owner():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)

    def insert(session: Session) -> str:
        memory = Memory(owner_id="operator", content_enc="x")
        session.add(memory)
        session.flush()
        return memory.id

    memory_id = await in_session(engine, insert)

    row = await get_owned(engine, Memory, memory_id, "operator", what="memory")
    assert row.id == memory_id and row.owner_id == "operator"


class TestLosingTheWriteLock:
    """The other tests run on `:memory:`, one connection with no contention, while the product
    has agent turns and write-behind drainers writing to one file at once."""

    async def test_a_locked_write_is_tried_again(self):
        engine = make_engine("sqlite:///:memory:")
        init_db(engine)
        attempts = 0

        def work(_session: Session) -> str:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise _locked()
            return "written"

        assert await in_session(engine, work) == "written"
        assert attempts == 2

    @pytest.mark.parametrize(
        ("reads_first", "commits", "level"),
        [(True, True, "DEBUG"), (True, False, "DEBUG"), (False, False, "WARNING")],
        ids=["read before a commit", "read under a held lock", "waited for a held lock"],
    )
    async def test_only_a_lock_that_was_waited_on_is_warned_about(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
        reads_first: bool,
        commits: bool,
        level: str,
    ):
        monkeypatch.setattr("core.db.BUSY_TIMEOUT_MS", 200)
        engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
        with engine.begin() as setup:
            _ = setup.exec_driver_sql("CREATE TABLE t (i INTEGER)")
        attempts = 0

        with engine.connect() as other:

            def work(session: Session) -> None:
                nonlocal attempts
                attempts += 1
                connection = session.connection()
                if reads_first:
                    _ = connection.exec_driver_sql("SELECT * FROM t").all()
                if attempts == 1:
                    _ = other.exec_driver_sql("INSERT INTO t VALUES (1)")
                    if commits:
                        other.commit()
                    else:
                        # Past the first attempt's wait, and within the second's.
                        threading.Timer(0.35, other.rollback).start()
                _ = connection.exec_driver_sql("INSERT INTO t VALUES (2)")

            with caplog.at_level(logging.DEBUG, logger="core.db"):
                await in_session(engine, work)
        assert attempts == 2
        assert [r.levelname for r in caplog.records] == [level]
        engine.dispose()

    async def test_a_retry_cannot_be_overtaken_between_its_read_and_its_write(self, tmp_path: Path):
        engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
        with engine.begin() as setup:
            _ = setup.exec_driver_sql("CREATE TABLE t (i INTEGER)")
        overtaken: list[bool] = []

        with engine.connect() as other:
            _ = other.exec_driver_sql("PRAGMA busy_timeout=0")
            other.rollback()

            def work(session: Session) -> None:
                connection = session.connection()
                _ = connection.exec_driver_sql("SELECT * FROM t").all()
                try:
                    _ = other.exec_driver_sql("INSERT INTO t VALUES (1)")
                    other.commit()
                    overtaken.append(True)
                except OperationalError:
                    other.rollback()
                    overtaken.append(False)
                _ = connection.exec_driver_sql("INSERT INTO t VALUES (2)")

            await in_session(engine, work)
        assert overtaken == [True, False]
        engine.dispose()

    async def test_it_gives_up_rather_than_retrying_forever(self):
        engine = make_engine("sqlite:///:memory:")
        init_db(engine)
        attempts = 0

        def work(_session: Session) -> None:
            nonlocal attempts
            attempts += 1
            raise _locked()

        with pytest.raises(OperationalError):
            await in_session(engine, work)
        # A caller blocked forever on a lock nobody is releasing is worse than one told.
        assert attempts == LOCK_RETRIES + 1

    async def test_a_real_fault_is_raised_at_once(self):
        engine = make_engine("sqlite:///:memory:")
        init_db(engine)
        attempts = 0

        def work(_session: Session) -> None:
            nonlocal attempts
            attempts += 1
            raise OperationalError("SELECT …", {}, Exception("no such column: nope"))

        with pytest.raises(OperationalError):
            await in_session(engine, work)
        # Retrying a missing column turns a fast, legible failure into a slow one.
        assert attempts == 1
