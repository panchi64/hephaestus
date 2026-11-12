"""Each shared folder's own `.git` as it was when a conversation machine mounted it.

A `.git` that appears at a project's root, or replaces the one there, while the agent works
is the agent's: its config can name a filter or fsmonitor that the backend's git (a status
probe, a commit) would run on the host. The git watch records the root's `.git` when the
machine starts, puts back or moves out what changes, and :func:`run_git` refuses a root
whose `.git` no longer matches in the moments before the watch catches up.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from services.home.within import read_within

type Kind = Literal["none", "dir", "file", "other"]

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
    """The recorded `.git` of every root a machine mounts writable, by resolved root."""

    def __init__(self) -> None:
        self._recorded: dict[Path, OwnGit] = {}

    def record(self, root: Path) -> OwnGit:
        now = own_git_now(root)
        self._recorded[root.resolve()] = now
        return now

    def recorded(self, root: Path) -> OwnGit | None:
        return self._recorded.get(root.resolve())

    def intact(self, root: Path) -> bool:
        """Whether ``root``'s `.git` is the one recorded; True for a root not recorded."""
        recorded = self._recorded.get(root.resolve())
        return recorded is None or own_git_now(root) == recorded

    def forget(self, root: Path) -> None:
        _ = self._recorded.pop(root.resolve(), None)


#: One per process: the watch writes it and the backend's git reads it.
OWN_GITS = OwnGits()
