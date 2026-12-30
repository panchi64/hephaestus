"""Merging a file's rows into this host (`BACKUP-2`).

Every incoming row is stamped with the importing operator's ``owner_id`` and then tested
before it is written: against the primary key, then against the surface's own natural key (a
skill's name, a memory's text, an upload's bytes). Anything that matches is skipped, so a
second import of a file changes nothing and one from another host merges.

Ids are **preserved** rather than reissued, which keeps a skill's files attached to their
skill. The exception is a *skipped twin*: a skill already here under its own id is not
written, so rows still carrying the file's id for it would point at nothing. The merge records
file-id → local-id for it, and re-points the rows that refer to it before they are written.

Rows are written a **unit** at a time: a row with the missing rows under it and all their parts.
A thread is one unit, so an import that stops midway leaves whole threads behind and never a
truncated one that the next import would skip as already here. A sub-agent's thread deleted
here comes back under its parent when this host still knows it (``lineage``).
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from sqlalchemy import Engine, delete, select, update
from sqlalchemy.exc import OperationalError, StatementError
from sqlmodel import Session

from core.db import in_session
from core.vault import Vault
from models._fields import new_id
from services.shapes import as_int, as_list

from .codec import RowCodec
from .lineage import FileRow, LocalThreads
from .manifest import BackupEntity, BackupModel, discover_entities
from .reader import columns_of, is_counted, is_host_sealed, is_private
from .report import BackupImportReport

logger = logging.getLogger(__name__)

#: What one transaction writes at most: SQLite has a single writer, and the drainers that
#: persist a running chat wait for it.
_MAX_UNITS = 200
_MAX_WEIGHT = 8 * 1024 * 1024

_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
#: Every id this app makes (``models._fields.new_id``). Some name a folder, and where the disk
#: ignores letter case, one that differs only by case names another row's.
_OWN_ID = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True)
class FileTable:
    """One entity's rows as a file carries them."""

    entity: BackupEntity
    rows: Sequence[FileRow]


@dataclass(frozen=True)
class _Told:
    """What the report may say of a family, restored or not."""

    counted: int
    #: Private here or in the file, so in no count.
    private: bool
    #: A sub-agent's own family, under a thread that isn't in it.
    sub_agent: bool


@dataclass
class _Unit:
    told: _Told
    #: An ordinary thread in it let go of a file that is private here.
    released_private: bool = False
    weight: int = 0
    #: Flushed one after another: a part's foreign key names a row of an earlier group.
    groups: list[list[BackupModel]] = field(default_factory=list)


@dataclass
class _Here:
    """What this host already holds of an entity."""

    ids: set[str]
    #: Those filed in the Private area here. A file's row that matches one goes unreported:
    #: saying it is already here would say it is hidden here.
    private: set[str]
    #: For each key the entity declares, the local id behind each value of it.
    keys: list[tuple[tuple[str, ...], dict[tuple[object, ...], str]]]
    #: The scratch rows a file's row turns into real ones, and what each took from the file.
    scratch: set[str]
    claimed: dict[str, dict[str, object]] = field(default_factory=dict[str, dict[str, object]])
    #: How its rows nest here, for an entity whose rows do.
    threads: LocalThreads | None = None

    def twin(self, entity: BackupEntity, values: Mapping[str, object]) -> str | None:
        """The local id of the row that is the same record under another id."""
        for columns, by_key in self.keys:
            key = _key(entity, columns, values)
            if key is not None and key in by_key:
                return by_key[key]
        return None

    def tells(self, entity: BackupEntity, family: list[FileRow]) -> _Told:
        nested_by = entity.spec.nested_by
        parent = family[0].get(nested_by) if nested_by is not None else None
        hidden = isinstance(parent, str) and parent in self.private
        private = hidden or any(is_private(entity, row) for row in family)
        return _Told(
            counted=0 if hidden else sum(is_counted(entity, row) for row in family),
            private=private,
            sub_agent=parent is not None and not private,
        )


class Merger:
    """One import. The id remap accumulates across it: the rows that need it are merged
    after the row whose id was replaced."""

    def __init__(
        self, engine: Engine, vault: Vault, owner_id: str, report: BackupImportReport
    ) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault
        self._owner_id: str = owner_id
        self._report: BackupImportReport = report
        self._remap: dict[str, str] = {}
        self._codecs: dict[str, RowCodec] = {}
        #: The ids a reference may name, by entity.
        self._targets: dict[str, set[str]] = {}

    async def merge(self, table: FileTable, parts: Sequence[FileTable]) -> None:
        """Merge ``table``, writing each row together with its ``parts``."""
        entity = table.entity
        here = await in_session(
            self._engine, lambda session: self._read(session, entity, [p.entity for p in parts])
        )
        by_parent = [(part.entity, _by_parent(part)) for part in parts]
        families = _families(entity, table.rows, here.ids)
        more = True
        while more:
            units, more = await asyncio.to_thread(
                self._next_units, entity, families, by_parent, here
            )
            if units:
                await self._write(entity, units, [part.entity for part in parts])
        if here.claimed:
            await in_session(self._engine, lambda session: _claim(session, entity, here.claimed))

    def _read(self, session: Session, entity: BackupEntity, parts: list[BackupEntity]) -> _Here:
        connection = session.connection()
        table = entity.model.__table__
        by_name = {known.name: known for known in discover_entities()}
        for ref in (ref for each in (entity, *parts) for ref in each.spec.refs):
            target = by_name[ref.entity].model.__table__
            self._targets[ref.entity] = set(connection.execute(select(target.c["id"])).scalars())

        keys = [key for key in (entity.spec.natural_key, *entity.spec.alternate_keys) if key]
        ids, flag = select(table.c["id"]), entity.spec.private_flag
        scratch = entity.spec.scratch_flag if entity.spec.claims else None
        here = _Here(
            scratch=set(connection.execute(ids.where(table.c[scratch])).scalars())
            if scratch
            else set(),
            ids=set(connection.execute(ids).scalars()),
            private=set(connection.execute(ids.where(table.c[flag])).scalars()) if flag else set(),
            keys=[(key, {}) for key in keys],
            threads=LocalThreads.read(session, self._owner_id) if entity.spec.nested_by else None,
        )
        columns = tuple(dict.fromkeys(name for key in keys for name in key))
        if not columns:
            return here
        read = ("id", *columns)
        stmt = columns_of(entity, read).where(table.c["owner_id"] == self._owner_id)
        codec = self._codec(entity)
        for row in connection.execute(stmt).mappings():
            values = codec.opened({name: row[name] for name in read})
            for key_columns, by_key in here.keys:
                key = _key(entity, key_columns, values)
                if key is not None:
                    _ = by_key.setdefault(key, str(values["id"]))
        return here

    def _next_units(
        self,
        entity: BackupEntity,
        families: Iterator[list[FileRow]],
        parts: list[tuple[BackupEntity, dict[str, list[FileRow]]]],
        here: _Here,
    ) -> tuple[list[_Unit], bool]:
        """The next transaction's worth of units, and whether the file may hold more."""
        units: list[_Unit] = []
        weight = 0
        for family in families:
            unit = self._unit(entity, family, parts, here)
            if unit is None:
                continue
            units.append(unit)
            weight += unit.weight
            if len(units) >= _MAX_UNITS or weight >= _MAX_WEIGHT:
                return units, True
        return units, False

    def _unit(
        self,
        entity: BackupEntity,
        family: list[FileRow],
        parts: list[tuple[BackupEntity, dict[str, list[FileRow]]]],
        here: _Here,
    ) -> _Unit | None:
        """A family ready to write, or None for one that is skipped or unreadable."""
        if is_host_sealed(entity, family[0]):
            return None
        told = here.tells(entity, family)
        try:
            unit = self._built(entity, family, parts, here)
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("backup: refused %s row (%s)", entity.name, type(exc).__name__)
            self._fail(entity, told)
            return None
        if isinstance(unit, str):
            if unit not in here.private:
                self._report.skipped[entity.spec.section] += told.counted
            return None
        return unit

    def _built(
        self,
        entity: BackupEntity,
        family: list[FileRow],
        parts: list[tuple[BackupEntity, dict[str, list[FileRow]]]],
        here: _Here,
    ) -> _Unit | str:
        """The family's rows sealed for this host, or the local id of its head when that is
        already here.

        Raises ``KeyError``, ``TypeError`` or ``ValueError`` for a row that can't be read.
        """
        head, file_id = self._localized(entity, family[0]), family[0]["id"]
        if not isinstance(file_id, str):
            raise TypeError("a row's id is text")
        if file_id in here.ids:
            return file_id
        local_id = here.twin(entity, head)
        if local_id is not None:
            self._remap[file_id] = local_id
            if local_id in here.scratch:
                # Decoded as a whole row is, so a value of the wrong shape refuses the row.
                row = self._codec(entity).decode(head)
                taken = [name for name in entity.spec.claims if name in head]
                here.claimed[local_id] = {name: getattr(row, name) for name in taken}
            return local_id
        if entity.spec.fresh_ids:
            head["id"] = self._remap[file_id] = new_id()

        rows = [head] + [self._localized(entity, row) for row in family[1:]]
        pieces = {
            part.name: [
                self._piece(part, piece, row["id"])
                for row in rows
                for piece in by_parent.get(str(row["id"]), ())
            ]
            for part, by_parent in parts
        }
        released = here.threads.fit(rows, pieces) if here.threads is not None else False
        unit = _Unit(told=here.tells(entity, rows), released_private=released)
        self._add(unit, entity, rows)
        for part, _ in parts:
            self._add(unit, part, pieces[part.name])
        return unit

    def _piece(self, part: BackupEntity, incoming: Mapping[str, object], parent: object) -> FileRow:
        """A part as this host would hold it, under the row it was grouped with."""
        values = self._localized(part, incoming)
        if part.spec.part_of is not None:
            values[part.spec.part_of.column] = parent
        return values

    def _add(self, unit: _Unit, entity: BackupEntity, rows: list[FileRow]) -> None:
        if not all(_OWN_ID.fullmatch(str(row["id"])) for row in rows):
            raise ValueError("an id isn't in the form this app makes")
        codec = self._codec(entity)
        unit.groups.append([codec.decode(row) for row in rows])
        unit.weight += sum(len(v) for row in rows for v in row.values() if isinstance(v, str))

    def _localized(self, entity: BackupEntity, incoming: Mapping[str, object]) -> FileRow:
        """A file's row as this host would hold it.

        Re-pointed before the identity tests: a child whose parent is a twin here is still the
        same child, and its natural key may be built from that very reference
        (``SkillFile`` keys on ``("skill_id", "relpath")``).
        """
        spec = entity.spec
        values = dict(incoming)
        if "owner_id" in entity.model.__table__.c:
            values["owner_id"] = self._owner_id
        self._reparent(values)
        for column in spec.quotes_ids:
            text = values.get(column)
            if isinstance(text, str) and self._remap:
                values[column] = _ID.sub(lambda m: self._remap.get(m[0], m[0]), text)
        for ref in spec.refs:
            named = values.get(ref.column)
            if named is not None and named not in self._targets[ref.entity]:
                values.update(dict.fromkeys((ref.column, *ref.clears)))
        for column, mapping in spec.restore_as.items():
            value = values.get(column)
            if isinstance(value, str):
                values[column] = mapping.get(value, value)
        return values

    def _reparent(self, values: FileRow) -> None:
        """Rewrite a row's references to ids this host actually uses.

        Substitution is by *value*, not against a declared list of foreign-key columns. An id
        is an opaque uuid4 hex, so a column holding one that a twin replaced is a reference to
        it whatever the column is named, both as a scalar (``SkillFile.skill_id``) and in a
        JSON list (``Message.attachment_ids``). The primary key is excluded: a row's own
        identity is never a reference to another row. One column deep: a reference inside a
        dict-valued column is not rewritten, and one spliced into text only where the entity
        declares ``quotes_ids``.
        """
        if not self._remap:
            return
        for name, value in values.items():
            if name == "id":
                continue
            items = as_list(value)
            if isinstance(value, str):
                values[name] = self._remap.get(value, value)
            elif items is not None:
                values[name] = [
                    self._remap.get(item, item) if isinstance(item, str) else item for item in items
                ]

    async def _write(
        self, entity: BackupEntity, units: list[_Unit], parts: list[BackupEntity]
    ) -> None:
        """Write the units in one transaction, or one by one when the database refuses a row
        among them, so only the unit it is in is lost."""

        def work(session: Session) -> None:
            for unit in units:
                heads = [model.id for model in unit.groups[0]]
                for part in parts:
                    # Left by a thread deleted here: it would hold a unique slot.
                    ref = part.spec.part_of
                    if ref is not None:
                        table = part.model.__table__
                        _ = session.connection().execute(
                            delete(table).where(table.c[ref.column].in_(heads))
                        )
                for group in unit.groups:
                    session.add_all(group)
                    session.flush()

        try:
            await in_session(self._engine, work)
        except OperationalError:
            # The database itself failed (a held lock, a full disk), not a row.
            raise
        except (StatementError, UnicodeError) as exc:
            if len(units) > 1:
                for unit in units:
                    await self._write(entity, [unit], parts)
                return
            logger.warning("backup: a %s row was refused (%s)", entity.name, type(exc).__name__)
            self._fail(entity, units[0].told)
            return
        self._report.imported[entity.spec.section] += sum(unit.told.counted for unit in units)
        self._report.released_private |= any(unit.released_private for unit in units)
        self._report.written.setdefault(entity.name, []).extend(
            model.id for unit in units for model in unit.groups[0]
        )

    def _fail(self, entity: BackupEntity, told: _Told) -> None:
        self._report.failed[entity.spec.section] += told.counted
        self._report.private_failed |= told.private
        self._report.sub_agents_failed |= told.sub_agent

    def _codec(self, entity: BackupEntity) -> RowCodec:
        if entity.name not in self._codecs:
            self._codecs[entity.name] = RowCodec(entity, self._vault)
        return self._codecs[entity.name]


def _claim(
    session: Session, entity: BackupEntity, claimed: Mapping[str, dict[str, object]]
) -> None:
    """Make each scratch row a real one, with what the file's row gave it."""
    table, flag = entity.model.__table__, entity.spec.scratch_flag
    assert flag is not None  # only an entity with one has scratch rows to claim
    for local_id, values in claimed.items():
        _ = session.connection().execute(
            update(table).where(table.c["id"] == local_id).values({**values, flag: False})
        )


def _key(
    entity: BackupEntity, columns: tuple[str, ...], values: Mapping[str, object]
) -> tuple[object, ...] | None:
    """The identity two hosts would agree on, read off opened values. An alternate key with a
    null in it identifies nothing."""
    key = tuple(values.get(column) for column in columns)
    return None if columns != entity.spec.natural_key and None in key else key


def _by_parent(part: FileTable) -> dict[str, list[FileRow]]:
    """The parts of each parent, in the order they are inserted."""
    ref, sort_by = part.entity.spec.part_of, part.entity.spec.sort_by
    found: dict[str, list[FileRow]] = defaultdict(list)
    if ref is None:
        return found
    for row in part.rows:
        found[str(row.get(ref.column))].append(row)
    if sort_by is not None:
        for rows in found.values():
            rows.sort(key=lambda row: as_int(row.get(sort_by)) or 0)
    return found


def _families(
    entity: BackupEntity, rows: Iterable[FileRow], here: Collection[str]
) -> Iterator[list[FileRow]]:
    """Each missing row with the missing rows under it, its own first. One already here stands
    alone, so what is missing under it isn't taken for here as well."""
    nested_by = entity.spec.nested_by
    if nested_by is None:
        yield from ([row] for row in rows)
        return
    by_id: dict[str, FileRow] = {}
    for row in rows:
        row_id = str(row.get("id"))
        if row_id in here:
            yield [row]
        else:
            by_id[row_id] = row

    def root(row_id: str) -> str:
        seen: set[str] = set()
        while row_id not in seen:
            seen.add(row_id)
            parent = by_id[row_id].get(nested_by)
            if not isinstance(parent, str) or parent not in by_id:
                break
            row_id = parent
        return row_id

    families: dict[str, list[FileRow]] = defaultdict(list)
    for row_id, row in by_id.items():
        head = root(row_id)
        families[head].insert(0 if head == row_id else len(families[head]), row)
    yield from families.values()
