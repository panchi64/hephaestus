"""Backup & restore (`BACKUP-1`, `BACKUP-2`).

- ``manifest``: *what* goes in a backup, discovered from the ``__backup__`` markers the
  entities carry, and what stays behind, with the reason.
- ``envelope``: *the file*, one JSON envelope whose payload is sealed under a separate,
  operator-supplied backup secret, portable to any other host.
- ``reader`` and ``codec``: which rows are in, and how one is carried.
- ``checks``: what a row must hold for this app to read it back.
- ``merge``: writing a file's rows here without duplicating.
- ``lineage``: which threads here a file's threads may join.
- ``service``: the export and the import, start to finish.
- ``aftercare``: what the rest of the app rebuilds once an import has landed.
"""

from .aftercare import ImportAftercare
from .envelope import (
    MAX_FILE_BYTES,
    TOO_LARGE,
    BackupFormatError,
    BackupSecretError,
    BackupTooLargeError,
    SealedFile,
)
from .manifest import BackupEntity, discover_entities, not_included, sections
from .report import BackupImportReport, BackupManifest, BackupManifestItem
from .service import BackupPayloadError, BackupService

__all__ = [
    "MAX_FILE_BYTES",
    "TOO_LARGE",
    "BackupEntity",
    "BackupFormatError",
    "BackupImportReport",
    "BackupManifest",
    "BackupManifestItem",
    "BackupPayloadError",
    "BackupSecretError",
    "BackupService",
    "BackupTooLargeError",
    "ImportAftercare",
    "SealedFile",
    "discover_entities",
    "not_included",
    "sections",
]
