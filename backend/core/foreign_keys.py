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
    """Run a migration with enforcement off. Raises `SchemaMigrationError` if it left a row
    whose parent is gone, or if enforcement doesn't come back on.

    Rows orphaned before it are no fault of the migration, and refusing to open over them would
    shut the operator out: those a deletion should have taken along are deleted, and any others
    are logged and left."""
    if connection.dialect.name != "sqlite":
        yield
        return
    _finish_deletions(connection)
    before = _counted(connection)
    _enforce(connection, on=False)
    try:
        yield
        connection.commit()
        broken = _counted(connection) - before
        if broken:
            raise SchemaMigrationError(f"foreign-key integrity broken by migration: {broken}")
    finally:
        _enforce(connection, on=True)
    if before:
        logger.warning("database: rows whose parent is gone: %s", dict(before))


def _enforce(connection: Connection, *, on: bool) -> None:
    connection.rollback()
    _ = _rows(connection, f"PRAGMA foreign_keys={'ON' if on else 'OFF'}")
    if _rows(connection, "PRAGMA foreign_keys") != [(int(on),)]:
        raise SchemaMigrationError(f"foreign keys couldn't be turned {'on' if on else 'off'}")


def _finish_deletions(connection: Connection) -> None:
    """Delete the orphans whose key says they go with their parent."""
    deleted: Counter[str] = Counter()
    # Deleting an orphan can orphan rows of its own that no key takes along.
    while True:
        due = [orphan for orphan in _orphans(connection) if _goes_with_parent(connection, orphan)]
        if not due:
            break
        for table, row_id, _, _ in due:
            _ = connection.exec_driver_sql(f'DELETE FROM "{table}" WHERE rowid = ?', (row_id,))
            deleted[table] += 1
        connection.commit()
    connection.rollback()
    if deleted:
        logger.warning("database: finished earlier deletions: %s", dict(deleted))


def _goes_with_parent(connection: Connection, orphan: _Orphan) -> bool:
    table, row_id, _, key = orphan
    if row_id is None:
        return False
    keys = _rows(connection, f'PRAGMA foreign_key_list("{table}")')
    return any(row[0] == key and row[6] == "CASCADE" for row in keys)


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
