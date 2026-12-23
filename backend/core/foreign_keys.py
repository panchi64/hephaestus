"""SQLite foreign keys around a migration: off while tables are rebuilt, checked, and on again.

Batch mode rebuilds a table by dropping the original, which fails with enforcement on while
other rows reference it. SQLite ignores the switch inside a transaction without saying so, so
it is set outside one and read back.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from typing import cast

from sqlalchemy import Connection

from core.exceptions import SchemaMigrationError

logger = logging.getLogger(__name__)

#: A row whose parent is gone: its table, its row id, the parent's table, which key.
type _Orphan = tuple[str, int | None, str, int]


@contextmanager
def foreign_keys_off(connection: Connection) -> Generator[None]:
    """Run every migration that is due in one transaction, with enforcement off. Raises
    `SchemaMigrationError`, with the database as it was, if they left a row whose parent is gone,
    and also if enforcement doesn't come back on.

    Rows orphaned before them are no fault of theirs, and refusing to open over those would shut
    the operator out. What their keys say of a deletion is done to them, by the keys as they are
    after the migrations, and any others are logged and left."""
    if connection.dialect.name != "sqlite":
        yield
        return
    _enforce(connection, on=False)
    try:
        before = _counted(connection)
        # Alembic leaves a transaction that is already open to whoever opened it.
        with connection.begin():
            yield
            broken = _counted(connection) - before
            if broken:
                raise SchemaMigrationError(f"foreign-key integrity broken by migration: {broken}")
        _finish_deletions(connection)
        left = _counted(connection)
    finally:
        _enforce(connection, on=True)
    if left:
        logger.warning("database: rows whose parent is gone: %s", dict(left))


def _enforce(connection: Connection, *, on: bool) -> None:
    connection.rollback()
    _ = _rows(connection, f"PRAGMA foreign_keys={'ON' if on else 'OFF'}")
    if _rows(connection, "PRAGMA foreign_keys") != [(int(on),)]:
        raise SchemaMigrationError(f"foreign keys couldn't be turned {'on' if on else 'off'}")


def _finish_deletions(connection: Connection) -> None:
    """Do to each orphan what its key says of a deleted parent: delete it, or clear the key."""
    done: Counter[str] = Counter()
    # Deleting an orphan orphans the rows that refer to it, as enforcement is off.
    while True:
        due = [
            (statement, orphan)
            for orphan in _orphans(connection)
            if (statement := _finishing(connection, orphan)) is not None
        ]
        if not due:
            break
        for statement, (table, row_id, _, _) in due:
            _ = connection.exec_driver_sql(statement, (row_id,))
            done[f"{statement.split()[0].lower()} {table}"] += 1
        connection.commit()
    connection.rollback()
    if done:
        logger.warning("database: finished earlier deletions: %s", dict(done))


def _finishing(connection: Connection, orphan: _Orphan) -> str | None:
    """The statement that finishes the deletion of an orphan's parent, for its row id, or ``None``
    when the key has no rule for that."""
    table, row_id, _, key = orphan
    if row_id is None:
        return None
    keys = _rows(connection, f'PRAGMA foreign_key_list("{table}")')
    # Its columns: id, seq, table, from, to, on_update, on_delete, match.
    columns = [row for row in keys if row[0] == key]
    rules = {row[6] for row in columns}
    if rules == {"CASCADE"}:
        return f'DELETE FROM "{table}" WHERE rowid = ?'
    if rules == {"SET NULL"}:
        cleared = ", ".join(f'"{row[3]}" = NULL' for row in columns)
        return f'UPDATE "{table}" SET {cleared} WHERE rowid = ?'
    return None


def _orphans(connection: Connection) -> list[_Orphan]:
    return cast("list[_Orphan]", _rows(connection, "PRAGMA foreign_key_check"))


def _counted(connection: Connection) -> Counter[str]:
    """How many orphans each table has by parent. A rebuild may give its rows new ids."""
    return Counter(f"{table} without {parent}" for table, _, parent, _ in _orphans(connection))


def _rows(connection: Connection, statement: str) -> list[tuple[object, ...]]:
    """Run a statement on the driver's own connection, where SQLAlchemy opens no transaction."""
    cursor = connection.connection.cursor()
    try:
        cursor.execute(statement)
        return cast("list[tuple[object, ...]]", cursor.fetchall())
    finally:
        cursor.close()
