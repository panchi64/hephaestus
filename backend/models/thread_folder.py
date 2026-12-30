"""A folder the operator gave one thread from its composer.

The folder itself is a `Project` row, whose path is sealed; this row is only the thread's
access to it. It is policy, not content, so nothing here is sealed.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar

from sqlalchemy import UniqueConstraint
from sqlmodel import Field

from models._fields import new_id, utcnow
from models._table import Table, TableArgs


class ThreadFolder(Table, table=True):
    __tablename__: ClassVar[str] = "thread_folders"
    __table_args__: ClassVar[TableArgs] = (
        UniqueConstraint("owner_id", "conversation_id", "project_id", name="uq_thread_folder"),
    )

    id: str = Field(default_factory=new_id, primary_key=True)
    owner_id: str = Field(index=True)
    conversation_id: str = Field(index=True)
    project_id: str = Field(index=True)
    writable: bool = True
    created_at: datetime = Field(default_factory=utcnow)
