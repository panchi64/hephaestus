"""Which of this host's rows are in an owner's backup, and reading them a batch at a time."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from typing import cast

from sqlalchemy import Column, ColumnElement, Select, func, select
from sqlmodel import Session, col

from models.app_setting import AppSetting
from services.private_area import PIN_VERIFIER_KEY

from .manifest import BackupEntity, discover_entities

#: Set once a backup has been restored into this workspace.
RESTORED_KEY = "backup.restored"

#: Rows held in memory at once. A sized entity's rows can each be a whole file.
_BATCH = 200
_SIZED_BATCH = 1


def is_counted(entity: BackupEntity, values: Mapping[str, object]) -> bool:
    """Whether a row shows up in the numbers the operator reads."""
    return _is_theirs(entity, values) and not _is_private(entity, values)


def is_uncounted_private(entity: BackupEntity, values: Mapping[str, object]) -> bool:
    """Whether a row is the operator's own and stays out of the numbers for being private."""
    return _is_theirs(entity, values) and _is_private(entity, values)


def _is_theirs(entity: BackupEntity, values: Mapping[str, object]) -> bool:
    scratch = entity.spec.scratch_flag
    return entity.spec.part_of is None and not (scratch is not None and values.get(scratch))


def _is_private(entity: BackupEntity, values: Mapping[str, object]) -> bool:
    flag = entity.spec.private_flag
    return flag is not None and bool(values.get(flag))


def is_host_sealed(entity: BackupEntity, values: Mapping[str, object]) -> bool:
    """Whether a row is a preference sealed under its own host's key, which opens nowhere
    else. A restored PIN verifier would lock the operator out of the Private area for good."""
    key = values.get("key")
    return (
        entity.name == AppSetting.__name__
        and isinstance(key, str)
        and (key == PIN_VERIFIER_KEY or key.endswith("_enc"))
    )


def columns_of(entity: BackupEntity, names: Iterable[str]) -> Select[tuple[object, ...]]:
    """A select of the entity's named columns."""
    table = entity.model.__table__
    return cast("Select[tuple[object, ...]]", select(*(table.c[name] for name in names)))


class OwnedRows:
    """The owner's backed-up rows, read through one session so an export is one moment."""

    def __init__(self, session: Session, owner_id: str) -> None:
        self._session: Session = session
        self._owner_id: str = owner_id
        self._by_name: dict[str, BackupEntity] = {e.name: e for e in discover_entities()}
        self._members: dict[str, frozenset[str]] = {}

    def stream(self, entity: BackupEntity, columns: tuple[str, ...]) -> Iterator[dict[str, object]]:
        """Every row of ``entity`` that is backed up, as stored."""
        table, spec = entity.model.__table__, entity.spec
        stmt = columns_of(entity, columns)
        # The column that names a thread, and the threads that are in: a part belongs through
        # its parent, and a scratch thread is told apart from a sub-agent's by its ancestry.
        within: tuple[str, frozenset[str]] | None = None
        if spec.part_of is not None:
            parent = self._by_name[spec.part_of.entity]
            within = (spec.part_of.column, self._ids(parent))
            order: list[Column[object]] = [table.c[spec.part_of.column]]
            if spec.sort_by is not None:
                order.append(table.c[spec.sort_by])
            stmt = stmt.order_by(*order)
        else:
            stmt = stmt.where(table.c["owner_id"] == self._owner_id)
            if spec.scratch_flag is not None:
                within = ("id", self._ids(entity))
        batch = _SIZED_BATCH if spec.size_column is not None else _BATCH
        result = self._session.connection().execute(stmt, execution_options={"yield_per": batch})
        for row in result.mappings():
            values: dict[str, object] = {name: row[name] for name in columns}
            if within is not None and values[within[0]] not in within[1]:
                continue
            if not is_host_sealed(entity, values):
                yield values

    def may_hold_private(self) -> bool:
        """Whether this host can hold private rows: a PIN is set, or a backup was restored
        here, which can bring some to a host without one. Answered from those two facts, so
        asking for the PIN says nothing about what is there; the rows themselves are only a
        backstop for a private row that arrived some other way."""
        connection = self._session.connection()
        marks = select(col(AppSetting.id)).where(
            col(AppSetting.owner_id) == self._owner_id,
            col(AppSetting.key).in_((PIN_VERIFIER_KEY, RESTORED_KEY)),
        )
        if connection.execute(marks.limit(1)).first() is not None:
            return True
        for entity in self._by_name.values():
            if entity.spec.private_flag is None:
                continue
            table = entity.model.__table__
            stmt = select(table.c["id"]).where(
                table.c["owner_id"] == self._owner_id, table.c[entity.spec.private_flag]
            )
            if connection.execute(stmt.limit(1)).first() is not None:
                return True
        return False

    def count(self, entity: BackupEntity) -> int:
        """How many rows of ``entity`` the operator is told about, counted in SQL."""
        if entity.spec.part_of is not None:
            return 0
        stmt = select(func.count()).select_from(entity.model.__table__)
        return self._session.connection().execute(stmt.where(*self._counted(entity))).scalar_one()

    def size(self, entity: BackupEntity) -> int | None:
        """The bytes those rows add up to, or None for an entity with no sizes."""
        if entity.spec.size_column is None:
            return None
        sizes = cast("Column[int]", entity.model.__table__.c[entity.spec.size_column])
        stmt = select(func.sum(sizes)).where(*self._counted(entity))
        return self._session.connection().execute(stmt).scalar() or 0

    def _counted(self, entity: BackupEntity) -> list[ColumnElement[bool]]:
        """:func:`is_counted` as SQL, for the owner's rows."""
        table, spec = entity.model.__table__, entity.spec
        where: list[ColumnElement[bool]] = [table.c["owner_id"] == self._owner_id]
        where += [
            table.c[flag].is_(False)
            for flag in (spec.scratch_flag, spec.private_flag)
            if flag is not None
        ]
        if entity.name == AppSetting.__name__:
            where.append(table.c["key"] != PIN_VERIFIER_KEY)
            where.append(~table.c["key"].endswith("_enc", autoescape=True))
        return where

    def _ids(self, entity: BackupEntity) -> frozenset[str]:
        """The ids of the entity's rows that are in."""
        known = self._members.get(entity.name)
        if known is not None:
            return known
        table, spec = entity.model.__table__, entity.spec
        parents: dict[str, object] = {}
        scratch: set[str] = set()
        columns = [name for name in ("id", spec.nested_by, spec.scratch_flag) if name is not None]
        stmt = columns_of(entity, columns).where(table.c["owner_id"] == self._owner_id)
        for row in self._session.connection().execute(stmt).mappings():
            values: dict[str, object] = {name: row[name] for name in columns}
            row_id = str(values["id"])
            parents[row_id] = values[spec.nested_by] if spec.nested_by else None
            if spec.scratch_flag and values[spec.scratch_flag]:
                scratch.add(row_id)

        def is_in(row_id: str) -> bool:
            at: object = row_id
            seen: set[object] = set()
            while at in scratch and at not in seen:
                seen.add(at)
                at = parents.get(str(at))
            return at in parents and at not in scratch

        members = frozenset(filter(is_in, parents))
        self._members[entity.name] = members
        return members
