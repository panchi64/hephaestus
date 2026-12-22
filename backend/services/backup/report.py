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
    # Groups in the file this build has no table for: a backup from a newer version.
    unknown: tuple[str, ...] = ()
    #: The ids of the rows written, by entity name, for the work that follows an import.
    written: dict[str, list[str]] = field(default_factory=dict)

    def open(self, section: str) -> None:
        """Report on a section even when the file holds nothing of it."""
        for totals in (self.imported, self.skipped, self.failed):
            _ = totals.setdefault(section, 0)
