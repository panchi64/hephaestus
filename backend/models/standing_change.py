"""A standing-instruction file a command the agent ran left behind.

Project `CLAUDE.md`/`AGENTS.md`, project skills and pinned memories reach every later
request as instructions. File-tool writes ask the operator first; a command can't be asked
about, so its result is recorded here and read as data until an approved write or the
operator's own edit replaces it. Only the digest is kept, so nothing is sealed.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar

from sqlmodel import Field

from models._fields import utcnow
from models._table import Table


class StandingChange(Table, table=True):
    __tablename__: ClassVar[str] = "standing_changes"

    #: The file's absolute path on the host.
    host_path: str = Field(primary_key=True)
    #: SHA-256 of the bytes the command left; other content there is not the command's.
    sha256: str
    changed_at: datetime = Field(default_factory=utcnow)
