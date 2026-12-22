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

from sqlalchemy import Column
from sqlalchemy.types import TypeDecorator

from core.vault import Vault

from .manifest import BackupEntity, BackupModel

type _Kind = Literal["bytes", "datetime", "json", "plain"]


@dataclass(frozen=True)
class _Field:
    kind: _Kind
    sealed: bool


def _column_kind(column: Column[object]) -> _Kind:
    """How a column's value is carried in JSON. Driven by the declared type, not by
    sniffing values, so the encoding is exact both ways (a JSON column holding a string
    that *looks* like a timestamp is never re-parsed as one).

    A decorated type is read through to what it decorates: SQLModel declares every
    ``datetime`` field as its own ``UTCDateTime`` decorator over ``DateTime``, and a
    decorator reports no ``python_type`` of its own."""
    column_type = column.type
    if isinstance(column_type, TypeDecorator):
        column_type = column_type.impl_instance
    try:
        python_type = column_type.python_type
    except NotImplementedError:  # JSON and other structural columns
        return "json"
    if python_type is bytes:
        return "bytes"
    if python_type is datetime:
        return "datetime"
    return "plain"


class RowCodec:
    """Encodes and decodes the rows of one entity."""

    def __init__(self, entity: BackupEntity, vault: Vault) -> None:
        self._entity: BackupEntity = entity
        self._vault: Vault = vault
        self._fields: dict[str, _Field] = {
            column.name: _Field(
                kind=_column_kind(column),
                sealed=column.name.endswith("_enc") or column.name in entity.spec.sealed,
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

        Raises ``ValueError`` or ``TypeError`` for a value its column can't hold.
        """
        built: dict[str, object] = {}
        for name, spec in self._fields.items():
            if name not in values:
                continue
            value = _from_json(values[name], spec.kind)
            built[name] = self._seal(name, value) if spec.sealed else value
        return self._entity.model(**built)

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


def _from_json(value: object, kind: _Kind) -> object:
    if value is None:
        return None
    if kind == "bytes":
        if not isinstance(value, str | bytes):
            raise TypeError("a bytes column is carried as base64 text")
        return base64.b64decode(value)
    if kind == "datetime":
        if not isinstance(value, str):
            raise TypeError("a datetime column is carried as ISO text")
        return datetime.fromisoformat(value)
    return value
