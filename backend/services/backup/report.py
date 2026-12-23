"""What an export held and what an import did."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime

from pydantic import TypeAdapter

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackupManifestItem:
    """One exported group and how much of it there was. ``size`` is its bytes, for a group
    whose files have sizes. Private threads and uploads are never counted."""

    name: str
    count: int
    size: int | None = None


@dataclass(frozen=True)
class BackupManifest:
    created_at: datetime
    items: tuple[BackupManifestItem, ...]

    def to_json(self) -> str:
        return _MANIFEST.dump_json(self).decode()

    @classmethod
    def from_json(cls, raw: str) -> BackupManifest | None:
        try:
            return _MANIFEST.validate_json(raw)
        except ValueError:
            # A corrupted marker is a missing marker, never a failed page load.
            logger.warning("backup: stored last-export manifest is unreadable")
            return None


_MANIFEST = TypeAdapter(BackupManifest)


@dataclass
class BackupImportReport:
    """What a merge did, per group. A private thread or upload is restored without being
    counted here, as in the manifest."""

    imported: dict[str, int] = field(default_factory=dict)
    #: Already here, so left alone.
    skipped: dict[str, int] = field(default_factory=dict)
    #: In the file but not restorable: damaged, or refused by this host's own rules.
    failed: dict[str, int] = field(default_factory=dict)
    #: Tables in the file this build doesn't have.
    unknown: tuple[str, ...] = ()
    #: Columns in the file this build doesn't have, by group: ``Message.reaction``.
    unread: dict[str, list[str]] = field(default_factory=dict)
    #: Something private couldn't be restored. No count, since one would size the area.
    private_failed: bool = False
    #: A sub-agent's thread couldn't be restored under the thread that is here. One still
    #: hidden is in no count, and this is all that is said of it.
    sub_agents_failed: bool = False
    #: Restored ordinary threads let go of a file that is private here.
    released_private: bool = False
    #: How many ordinary files here became private, since only private threads use them.
    moved_to_private: int = 0
    #: The ids of the rows written, by entity name, for the work that follows an import.
    #: Filled in as each transaction lands, so it is right even when the import fails.
    written: dict[str, list[str]] = field(default_factory=dict)

    def open(self, section: str) -> None:
        """Report on a section even when the file holds nothing of it."""
        for totals in (self.imported, self.skipped, self.failed):
            _ = totals.setdefault(section, 0)
