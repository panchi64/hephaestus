"""One row between the database and an export file.

A file holds opened values (the envelope seals the whole payload), so encoding unseals with
this host's vault and decoding seals again under the importing host's.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import TypeAdapter
from sqlalchemy import JSON, Column
from sqlalchemy.types import TypeDecorator

from core.vault import Vault

from .checks import check_row
from .manifest import BackupEntity, BackupModel

type _Kind = Literal["bytes", "datetime", "json", "text", "flag", "integer", "number"]

#: What SQLite holds in an integer column.
_INTEGER_LIMIT = 2**63


@dataclass(frozen=True)
class _Field:
    kind: _Kind
    sealed: bool
    #: The type its model declares, which a JSON column doesn't enforce by itself.
    shape: TypeAdapter[object]


def _column_kind(column: Column[object]) -> _Kind:
    """How a column's value is carried in JSON. Driven by the declared type, not by
    sniffing values, so the encoding is exact both ways (a JSON column holding a string
    that *looks* like a timestamp is never re-parsed as one).

    A decorated type is read through to what it decorates: SQLModel declares every
    ``datetime`` field as its own ``UTCDateTime`` decorator over ``DateTime``, and a
    decorator reports no ``python_type`` of its own.

    Raises ``TypeError`` for a type no backup carries yet."""
    column_type = column.type
    if isinstance(column_type, TypeDecorator):
        column_type = column_type.impl_instance
    if isinstance(column_type, JSON):
        return "json"
    kind = _KINDS.get(column_type.python_type)
    if kind is None:
        raise TypeError(f"a backup can't carry {column}")
    return kind


_KINDS: Mapping[type[object], _Kind] = {
    bytes: "bytes",
    datetime: "datetime",
    str: "text",
    bool: "flag",
    int: "integer",
    float: "number",
}


def _declared_shape(entity: BackupEntity, name: str) -> TypeAdapter[object]:
    declared = entity.model.model_fields[name].annotation
    if declared is None:
        raise TypeError(f"{entity.name}.{name} declares no type")
    return TypeAdapter(declared)


class RowCodec:
    """Encodes and decodes the rows of one entity."""

    def __init__(self, entity: BackupEntity, vault: Vault) -> None:
        self._entity: BackupEntity = entity
        self._vault: Vault = vault
        self._fields: dict[str, _Field] = {
            column.name: _Field(
                kind=_column_kind(column),
                sealed=column.name.endswith("_enc") or column.name in entity.spec.sealed,
                shape=_declared_shape(entity, column.name),
            )
            for column in entity.model.__table__.columns
            if column.name not in entity.spec.omit
        }

    @property
    def columns(self) -> tuple[str, ...]:
        """The columns that travel, in table order."""
        return tuple(self._fields)

    def opened(self, stored: Mapping[str, object]) -> dict[str, object]:
        """Stored values with the sealed ones unsealed: the shape a file's row is already
        in, so the two can be compared."""
        return {
            name: self._unseal(name, value) if self._fields[name].sealed else value
            for name, value in stored.items()
        }

    def encode(self, stored: Mapping[str, object]) -> dict[str, object]:
        """One stored row, opened and JSON-ready."""
        return {
            name: _to_json(value, self._fields[name].kind)
            for name, value in self.opened(stored).items()
        }

    def decode(self, values: Mapping[str, object]) -> BackupModel:
        """A file's row as a model instance, sealed under this host's key. A column the file
        doesn't carry takes its default.

        Raises ``KeyError``, ``ValueError`` or ``TypeError`` for a value its column can't hold
        or its reader couldn't read back.
        """
        row = {
            name: _from_json(values[name], spec)
            for name, spec in self._fields.items()
            if name in values
        }
        check_row(self._entity.name, row)
        return self._entity.model(
            **{
                name: self._seal(name, value) if self._fields[name].sealed else value
                for name, value in row.items()
            }
        )

    def _unseal(self, name: str, value: object) -> object:
        match value:
            case None:
                return None
            case bytes():
                return self._vault.decrypt_bytes(value)
            case str():
                return self._vault.decrypt_str(value)
            case _:
                raise TypeError(f"{self._entity.name}.{name} does not hold sealed text")

    def _seal(self, name: str, value: object) -> object:
        match value:
            case None:
                return None
            case bytes():
                return self._vault.encrypt_bytes(value)
            case str():
                return self._vault.encrypt_str(value)
            case _:
                raise TypeError(f"{self._entity.name}.{name} is not sealable text")


def _to_json(value: object, kind: _Kind) -> object:
    if kind == "bytes" and isinstance(value, bytes):
        return base64.b64encode(value).decode()
    if kind == "datetime" and isinstance(value, datetime):
        return value.isoformat()
    return value


def _from_json(value: object, field: _Field) -> object:
    kind = field.kind
    match kind, value:
        case "json", _:
            return field.shape.validate_python(value, strict=True)
        case (_, None) | ("text", str()) | ("flag", bool()):
            return value
        case "bytes", str():
            return base64.b64decode(value)
        case "datetime", str():
            return datetime.fromisoformat(value)
        case "integer", int() if (
            not isinstance(value, bool) and -_INTEGER_LIMIT <= value < _INTEGER_LIMIT
        ):
            return value
        case "number", int() | float() if not isinstance(value, bool):
            return float(value)
        case _:
            raise TypeError(f"a {kind} column can't hold what the file has")
