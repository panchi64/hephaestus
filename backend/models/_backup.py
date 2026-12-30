"""The backup marker: how an entity declares that it belongs in an export (`BACKUP-*`).

A table opts *itself* into backup by carrying a ``__backup__`` class attribute, exactly as it
carries ``__tablename__``:

.. code-block:: python

    class Memory(Table, table=True):
        __tablename__ = "memories"
        __backup__ = BackupSpec(section="memories", natural_key=("content_enc",))

``services/backup`` discovers markers by walking this package, so **there is no central list
to edit**: a new entity ships its own membership. SQLAlchemy's declarative machinery leaves
dunder names alone, so the marker is inert as far as the ORM is concerned.

Values here are declarations, never behavior. What "seal this column" or "skip a duplicate"
*means* lives in the service.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class BackupRef:
    """A column that names a row of another backed-up entity, by its class name.

    ``clears`` are the columns that mean nothing without the reference.
    """

    column: str
    entity: str
    clears: tuple[str, ...] = ()


@dataclass(frozen=True)
class BackupSpec:
    """One entity's place in an export.

    ``section`` is the operator-facing group the rows are exported under (a checkbox on the
    backup screen). Several entities may share one: a skill and its files.

    ``natural_key`` is what makes a record *the same record* on another host, so a merge-import
    can recognize it (`BACKUP-2`). Name the columns as they are declared, encrypted ones
    included: the importer compares **decrypted** values, since the same content re-sealed on
    another host is a different ciphertext. An empty key means the primary key is the only
    identity, so only a re-import of the very same rows dedupes.

    ``alternate_keys`` each identify the record alone, whenever none of their columns is null.

    ``order`` sorts entities within a section, lowest first, so a parent lands before rows that
    reference it.

    ``requires`` names the sections imported before this one, because its rows refer to theirs.

    ``fresh_ids`` gives each imported row a new id: for an entity whose id names something
    on the exporting host alone (a memory's file there).

    ``part_of`` makes a row a piece of its parent: it is exported with it, imported in the
    parent's transaction or not at all, and never counted.

    ``nested_by`` names the column holding a row's parent in the same table. A row that isn't
    here and everything missing under it are imported as one.

    ``scratch_flag`` is a boolean column: a row with it set is left out, unless it sits under
    a row that is in, and is never counted.

    ``claims`` names the columns a file's row gives the scratch row that is its twin here,
    which stops being scratch: the file knows the record as a real one.

    ``private_flag`` is a boolean column: a row with it set is backed up but never counted,
    since a count would say how much the Private area holds.

    ``size_column`` holds a row's size in bytes, for a section that shows its total.

    ``sealed`` names the vault-sealed columns that lack the ``_enc`` suffix.

    ``omit`` names columns that mean nothing on another host. They take their defaults there.

    ``quotes_ids`` names text columns that spell out other rows' ids.

    ``refs`` are references cleared on import when the row they name isn't there.

    ``restore_as`` maps a column's stored values to the ones a restored row takes.

    ``sort_by`` orders a parent's parts, for a table whose rows refer to earlier ones.
    """

    section: str
    natural_key: tuple[str, ...] = ()
    alternate_keys: tuple[tuple[str, ...], ...] = ()
    order: int = 0
    requires: tuple[str, ...] = ()
    fresh_ids: bool = False
    part_of: BackupRef | None = None
    nested_by: str | None = None
    scratch_flag: str | None = None
    claims: tuple[str, ...] = ()
    private_flag: str | None = None
    size_column: str | None = None
    sealed: tuple[str, ...] = ()
    omit: tuple[str, ...] = ()
    quotes_ids: tuple[str, ...] = ()
    refs: tuple[BackupRef, ...] = ()
    restore_as: Mapping[str, Mapping[str, str]] = field(
        default_factory=dict[str, Mapping[str, str]]
    )
    sort_by: str | None = None
