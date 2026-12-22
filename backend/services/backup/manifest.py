"""What goes in a backup: discovered from the models, never listed here (`BACKUP-1`).

An entity declares its own membership with a ``__backup__`` marker (``models/_backup.py``).
This module walks the ``models`` package, collects the marked tables off SQLModel's mapper
registry, and orders them for import: **adding a table to the backup is an edit in that
table's own file**, and a table nobody marked is simply never exported.

The walk imports every ``models.*`` module for the same reason ``migrations/env.py`` does: a
class the process never imported has no mapper, and would silently vanish from exports.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING, ClassVar, cast

from sqlalchemy import Table
from sqlmodel import SQLModel
from sqlmodel.main import default_registry

from models._backup import BackupSpec
from models._discovery import import_all_models


class BackupModel(SQLModel):
    """The shape every backed-up table shares, for typing only.

    No table inherits it, so ``isinstance``/``issubclass`` against it is always False.
    ``Message`` has no ``owner_id``: read it only on an entity that is not ``part_of`` another.
    """

    __table__: ClassVar[Table]
    id: str
    owner_id: str

    if TYPE_CHECKING:

        def __init__(self, **data: object) -> None:
            super().__init__(**data)


@dataclass(frozen=True)
class BackupEntity:
    """One marked table, paired with what its marker declared."""

    model: type[BackupModel]
    spec: BackupSpec

    @property
    def name(self) -> str:
        """The class name: how rows are keyed inside an export file, so the importer can
        find the table again without depending on section layout."""
        return self.model.__name__


def discover_entities() -> list[BackupEntity]:
    """Every table that marked itself for backup, in import order: a section after the ones
    it requires, then the marker's ``order`` (parents before children), then name."""
    import_all_models()
    found: dict[str, BackupEntity] = {}
    for mapper in default_registry.mappers:
        cls = mapper.class_
        # `__dict__`, not `getattr`: a subclass must declare its own membership rather
        # than inherit a parent's section by accident.
        spec = cls.__dict__.get("__backup__")
        if isinstance(spec, BackupSpec):
            found[cls.__name__] = BackupEntity(model=cls, spec=spec)
    rank = {name: at for at, name in enumerate(section_order(e.spec for e in found.values()))}
    return sorted(found.values(), key=lambda e: (rank[e.spec.section], e.spec.order, e.name))


def sections() -> tuple[str, ...]:
    """The operator-facing groups that actually have something behind them, in import order."""
    return tuple(dict.fromkeys(entity.spec.section for entity in discover_entities()))


def section_order(specs: Iterable[BackupSpec]) -> list[str]:
    """Every section after the ones it requires, alphabetical where nothing decides.

    Raises:
        ValueError: a marker requires a section that doesn't exist, or sections require
            each other in a circle, which no import order satisfies.
    """
    requires: dict[str, set[str]] = {}
    for spec in specs:
        requires.setdefault(spec.section, set()).update(spec.requires)
    for name, needed in requires.items():
        if missing := needed - requires.keys():
            raise ValueError(
                f"backup section {name!r} requires {', '.join(sorted(missing))}, "
                + "which no model declares"
            )
    sorter = TopologicalSorter(requires)
    try:
        sorter.prepare()
    except CycleError as exc:
        circle = cast("list[str]", exc.args[1])
        raise ValueError(
            f"backup sections require each other in a circle: {' → '.join(circle)}"
        ) from exc
    order: list[str] = []
    ready: list[str] = []
    while sorter.is_active():
        ready = sorted([*ready, *sorter.get_ready()])
        order.append(ready.pop(0))
        sorter.done(order[-1])
    return order
