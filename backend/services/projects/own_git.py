"""Each shared folder's own `.git` as it was when a conversation machine mounted it.

A `.git` that appears at a project's root, or replaces the one there, while the agent works
is the agent's: its config can name a filter or fsmonitor that the backend's git (a status
probe, a commit) would run on the host. The git watch records the root's `.git` when the
machine starts, puts back or moves out what changes, and :func:`run_git` refuses a root
whose `.git` no longer matches in the moments before the watch catches up.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, TypeAdapter

from services.home.within import read_within

logger = logging.getLogger(__name__)

#: "kept" is a root that had no `.git` at mount, whose agent-made one the operator let
#: stay: the watch leaves it in place, and the backend's git still never runs on it.
type Kind = Literal["none", "kept", "dir", "file", "other"]

#: The records of a root that had no `.git` of the operator's when a machine mounted it.
NO_OWN_GIT: frozenset[Kind] = frozenset({"none", "kept"})

#: More than a gitlink file ever holds.
_GITLINK_MAX_BYTES = 4096


@dataclass(frozen=True, slots=True)
class OwnGit:
    kind: Kind
    #: The `(st_dev, st_ino)` of what is there.
    ident: tuple[int, int] | None = None
    #: A gitlink file's bytes.
    text: bytes | None = None


def own_git_now(root: Path) -> OwnGit:
    """What sits at ``root/.git`` now, never followed."""
    try:
        info = os.lstat(root / ".git")
    except FileNotFoundError:
        return OwnGit("none")
    except OSError:
        return OwnGit("other")
    ident = (info.st_dev, info.st_ino)
    if stat.S_ISDIR(info.st_mode):
        return OwnGit("dir", ident)
    if stat.S_ISREG(info.st_mode):
        found = read_within(root, ".git", limit=_GITLINK_MAX_BYTES)
        return OwnGit("file", ident, found[0] if found is not None else None)
    return OwnGit("other", ident)


class OwnGits:
    """The recorded `.git` of every root a machine mounts writable, by resolved root.

    Kept on disk too (:meth:`persist_at`): a machine can outlive a backend crash, and a
    `.git` it plants meanwhile must not become the baseline the next process records. A
    clean stop forgets each record that still matches, so what survives one is a `.git`
    that changed, the agent's included.

    A file that is there but can't be read leaves every root untrusted (:attr:`unreadable`)
    until the operator repairs it: rebuilding the records would trust whatever `.git` is
    there now.
    """

    def __init__(self) -> None:
        self._recorded: dict[Path, OwnGit] = {}
        self._file: Path | None = None
        self._unreadable: str | None = None
        # Set once the records were dropped, when no root can be vouched for until one is
        # recorded again.
        self._let_go: bool = False

    @property
    def unreadable(self) -> str | None:
        """Why the records on disk could not be read, or None when they could."""
        return self._unreadable

    def persist_at(self, file: Path | None) -> None:
        """Keep the records in ``file`` from now on, taking over any it holds. None lets go of
        the file and every record in memory."""
        self._file = file
        self._unreadable = None
        self._recorded = {}
        self._let_go = file is None
        if file is None:
            return
        try:
            self._recorded = _load(file)
        except (OSError, ValueError) as exc:
            self._unreadable = (
                f"the record of each project's own git repository at {file} could not be "
                + f"read ({exc.__class__.__name__}); the backend's git stays off until the "
                + "operator repairs or deletes that file and restarts Hephaestus"
            )
            logger.error("git trust records unreadable: %s", self._unreadable, exc_info=True)

    def record(self, root: Path) -> OwnGit:
        now = own_git_now(root)
        if self._unreadable is None:
            self._let_go = False
            self._recorded[root.resolve()] = now
            self._save()
        return now

    def recorded(self, root: Path) -> OwnGit | None:
        return self._recorded.get(root.resolve())

    def keep(self, root: Path) -> bool:
        """Mark the `.git` the agent made at ``root``, a root recorded with none, as kept;
        False when the root has no such record."""
        recorded = self._recorded.get(root.resolve())
        if self._unreadable is not None or recorded is None or recorded.kind not in NO_OWN_GIT:
            return False
        self._recorded[root.resolve()] = OwnGit("kept")
        self._save()
        return True

    def unkeep(self, root: Path) -> None:
        """Put a kept root back to recorded with no `.git`, whatever is there now: reading
        the folder here would take an agent's `.git` for the root's own."""
        recorded = self._recorded.get(root.resolve())
        if self._unreadable is None and recorded is not None and recorded.kind == "kept":
            self._recorded[root.resolve()] = OwnGit("none")
            self._save()

    def intact(self, root: Path) -> bool:
        """Whether ``root``'s `.git` is the one recorded; True for a root not recorded,
        False for every root while the records are unreadable or were let go of. A kept
        root is intact only while it holds no `.git`, as it was at mount."""
        if self._unreadable is not None or self._let_go:
            return False
        recorded = self._recorded.get(root.resolve())
        if recorded is None:
            return True
        if recorded.kind == "kept":
            return own_git_now(root).kind == "none"
        return own_git_now(root) == recorded

    def forget(self, root: Path) -> None:
        if self._recorded.pop(root.resolve(), None) is not None:
            self._save()

    def _save(self) -> None:
        if self._file is None:
            return
        rows = [
            {
                "root": str(root),
                "kind": own.kind,
                "ident": list(own.ident) if own.ident is not None else None,
                "text": base64.b64encode(own.text).decode() if own.text is not None else None,
            }
            for root, own in self._recorded.items()
        ]
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            partial = self._file.with_suffix(".partial")
            _ = partial.write_text(json.dumps(rows))
            _ = partial.replace(self._file)
        except OSError:
            logger.warning("could not keep the recorded .git identities", exc_info=True)


class _Row(BaseModel):
    root: str
    kind: Kind
    ident: tuple[int, int] | None
    text: str | None


_ROWS = TypeAdapter(list[_Row])


def _load(file: Path) -> dict[Path, OwnGit]:
    """The records in ``file``; none when it doesn't exist yet.

    Raises:
        OSError: The file is there but can't be read.
        ValueError: Its contents are not records.
    """
    try:
        rows = _ROWS.validate_json(file.read_bytes())
    except FileNotFoundError:
        return {}
    return {
        Path(row.root): OwnGit(
            row.kind, row.ident, base64.b64decode(row.text) if row.text is not None else None
        )
        for row in rows
    }


#: One per process: the watch writes it and the backend's git reads it.
OWN_GITS = OwnGits()
