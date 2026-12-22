"""Every table is in the backup, or in `LEFT_OUT` with the reason it isn't."""

from __future__ import annotations

from sqlmodel import SQLModel

from services.backup import discover_entities
from services.backup.manifest import LEFT_OUT

from ._accounted import assert_accounted


def test_every_table_is_backed_up_or_says_why_not():
    backed_up = {entity.model.__table__.name for entity in discover_entities()}
    left_out = [table for each in LEFT_OUT for table in each.tables]
    assert len(left_out) == len(set(left_out)), "a table is left out for two reasons"
    assert_accounted(set(SQLModel.metadata.tables) - backed_up, left_out)
