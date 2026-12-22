"""Alembic environment.

Two ways in:

- **Runtime (startup auto-upgrade).** ``core.db.init_db`` puts the live engine on
  ``config.attributes['connection']`` and calls ``command.upgrade(..., 'head')``.
  We migrate on *that* engine — crucial for the in-memory test DBs, whose schema
  lives only on a single shared connection.
- **CLI (autogenerate / manual).** No connection is attached, so we build one
  from ``sqlalchemy.url`` (``alembic.ini``, overridable via ``HEPHAESTUS_DB_URL``).
  It holds no key, so it works only on an unencrypted scratch database; the live
  one is encrypted and migrates at unlock.

``target_metadata`` is the SQLModel registry, populated by importing every model
module, so ``--autogenerate`` sees the full schema. SQLite gets batch mode, since
several ``ALTER`` shapes require the table-rebuild dance there.
"""

from __future__ import annotations

import os

from alembic import context
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import DatabaseError
from sqlmodel import SQLModel

from core.db import make_engine
from core.exceptions import SchemaMigrationError
from core.foreign_keys import foreign_keys_off

# Import every model module so its tables register on SQLModel.metadata — walked
# from the package, so a new entity registers by existing, never by being listed.
from models._discovery import import_all_models

import_all_models()

config = context.config
target_metadata = SQLModel.metadata


def _run(connection: Connection) -> None:
    with foreign_keys_off(connection):
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # SQLite-safe ALTERs (table-rebuild under the hood)
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


def run_migrations_online() -> None:
    attributes: dict[str, object] = config.attributes
    attached = attributes.get("connection")
    if attached is not None:
        # A live engine or connection handed in by the app at startup.
        if isinstance(attached, Engine):
            with attached.connect() as connection:
                _run(connection)
        else:
            assert isinstance(attached, Connection)
            _run(attached)
        return

    url = os.environ.get("HEPHAESTUS_DB_URL") or config.get_main_option("sqlalchemy.url")
    if url is None:
        raise SchemaMigrationError("No database URL: set HEPHAESTUS_DB_URL or sqlalchemy.url.")
    engine = make_engine(url)
    with engine.connect() as connection:
        try:
            _ = connection.exec_driver_sql("SELECT count(*) FROM sqlite_master").scalar()
        except DatabaseError as exc:
            raise SchemaMigrationError(
                f"{url} is encrypted (or not a database); the live database migrates at "
                + "unlock, so point HEPHAESTUS_DB_URL at an unencrypted scratch copy."
            ) from exc
        _run(connection)


def run_migrations_offline() -> None:
    """Emit SQL without a DBAPI connection (``alembic upgrade --sql``)."""
    url = os.environ.get("HEPHAESTUS_DB_URL") or config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
