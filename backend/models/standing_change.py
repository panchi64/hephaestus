"""A version of a standing-instruction file the agent left behind unapproved.

Project `CLAUDE.md`/`AGENTS.md`, project skills and pinned memories reach every later
request as instructions. File-tool writes ask the operator first; a command can't be asked
about, so each version it leaves is recorded here and read as data whenever the file holds
it, including after a put-back brings it back. Only the digest is kept, so nothing is
sealed.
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
    #: SHA-256 of the bytes the agent left.
    sha256: str = Field(primary_key=True)
    changed_at: datetime = Field(default_factory=utcnow)
