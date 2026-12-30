"""What a VM command changed in the folders it could write, as one patch for the work log.

Each writable place is snapshotted into the checkpoint store (``checkpoints.py``) before
the command and read again after it, so a file a command creates, changes or deletes shows
the same way a file tool's edit does. The operator's checkouts use their project's store;
a worktree or the session folder has one of its own, keyed by its host folder. Regenerable
folders and files past the store's size cap are not snapshotted, so they don't show.

A background command is read from a baseline taken when it started, moved forward at each
check, so its changes show on the check that finds them.
"""

from __future__ import annotations

import builtins
import hashlib
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from services.revisions import unified_patch
from services.workspace import split_workspace_key

from .backend import Mount
from .changes import ChangeLog
from .checkpoints import (
    PLACE_KEY_PREFIX,
    PRIVATE_KEY_PREFIX,
    CheckpointError,
    Checkpoints,
    FileChange,
    Snapshot,
)
from .paths import HOME

#: The most of a patch the work log carries; a longer one is cut at a line and says so.
PATCH_CHARS = 40_000

type Trees = dict[Path, Snapshot]


@dataclass(frozen=True, slots=True)
class PlacedChange:
    """A changed file, by its path in the home and on the host, with the inode its name
    led to after the change (0 for none)."""

    path: str
    host: Path
    change: FileChange
    inode: int
    #: The name leads to another file than before, or to one where there was none, or to
    #: none: a link or a delete may have done it without writing.
    replaced: bool


@dataclass(frozen=True, slots=True)
class Baseline:
    """The writable places as they were, and the machines' write log number then
    (``services/vm/guest_writes.py``)."""

    trees: Trees
    seq: int


@dataclass
class CommandBaselines:
    """Each workspace's snapshot from before its background commands' unread changes."""

    _baselines: dict[str, Baseline] = field(default_factory=dict[str, Baseline])
    #: Start calls in flight, and the started commands whose end has not been read.
    _starting: dict[str, int] = field(default_factory=dict[str, int])
    _unread: dict[str, builtins.set[str]] = field(default_factory=dict[str, builtins.set[str]])

    def get(self, key: str) -> Baseline | None:
        return self._baselines.get(key)

    def set(self, key: str, baseline: Baseline) -> None:
        self._baselines[key] = baseline

    def drop(self, key: str) -> None:
        _ = self._baselines.pop(key, None)
        _ = self._starting.pop(key, None)
        _ = self._unread.pop(key, None)

    def starting(self, key: str) -> None:
        self._starting[key] = self._starting.get(key, 0) + 1

    def started(self, key: str, command_id: str | None) -> None:
        """A start call is over; ``command_id`` is None when it started nothing."""
        self._starting[key] = self._starting.get(key, 1) - 1
        if command_id is not None:
            self._unread.setdefault(key, builtins.set()).add(command_id)
        self._drop_if_idle(key)

    def is_unread(self, key: str, command_id: str) -> bool:
        """Whether this command was started here and its end has not been read."""
        return command_id in self._unread.get(key, ())

    def ended(self, key: str, command_id: str) -> None:
        """A command's end and the changes it left have been read."""
        if key in self._unread:
            self._unread[key].discard(command_id)
        self._drop_if_idle(key)

    async def threads_deleted(
        self, _owner_id: str, thread_ids: Collection[str], _private: frozenset[str]
    ) -> None:
        held = {*self._baselines, *self._starting, *self._unread}
        for key in [k for k in held if split_workspace_key(k)[0] in thread_ids]:
            self.drop(key)

    def _drop_if_idle(self, key: str) -> None:
        if not self._starting.get(key) and not self._unread.get(key):
            self.drop(key)


def store_key(store: Checkpoints, mount: Mount) -> str:
    """The checkpoint store a place's snapshots go in."""
    if mount.project_id is not None and ChangeLog.records(mount):
        return mount.project_id
    digest = hashlib.sha256(str(mount.root).encode()).hexdigest()[:16]
    prefix = PRIVATE_KEY_PREFIX if store.is_private(mount.root) else PLACE_KEY_PREFIX
    return f"{prefix}{digest}"


async def snapshot(store: Checkpoints, mounts: Iterable[Mount]) -> Trees:
    """Every writable place as it is now, but the folders added to the thread; one that can't
    be snapshotted is left out."""
    trees: Trees = {}
    for mount in mounts:
        if mount.added or not mount.writable or not mount.root.is_dir():
            continue
        try:
            trees[mount.root] = await store.tree(store_key(store, mount), mount.root)
        except CheckpointError:
            continue
    return trees


async def changes_since(
    store: Checkpoints, mounts: Iterable[Mount], before: Trees
) -> tuple[list[PlacedChange], Trees]:
    """What changed in each place since ``before``, and the snapshot it was read against."""
    after = await snapshot(store, mounts)
    placed: list[PlacedChange] = []
    for mount in mounts:
        old, new = before.get(mount.root), after.get(mount.root)
        if old is None or new is None or old.tree == new.tree:
            continue
        try:
            found = await store.changes_between(
                store_key(store, mount), mount.root, old.tree, new.tree
            )
        except CheckpointError:
            continue
        place = mount.place.path.removeprefix(f"{HOME}/")
        for c in found:
            was, now = old.inodes.get(c.path, 0), new.inodes.get(c.path, 0)
            placed.append(
                PlacedChange(
                    path=f"{place}/{c.path}",
                    host=mount.root / c.path,
                    change=c,
                    inode=now,
                    replaced=c.before is None or c.after is None or was != now,
                )
            )
    return placed, after


def render(changes: Sequence[PlacedChange]) -> str | None:
    """The changes as one git-style patch, capped for the wire; None for none."""
    return cap_patch("".join(_section(c) for c in changes))


def cap_patch(patch: str) -> str | None:
    """``patch`` cut at a line past :data:`PATCH_CHARS`, saying so; None for an empty one."""
    if not patch or len(patch) <= PATCH_CHARS:
        return patch or None
    # A `\` line is a patch note the diff view renders dim, outside any hunk's counts.
    kept = patch[: patch.rfind("\n", 0, PATCH_CHARS) + 1]
    return kept + f"\\ The rest of the change is cut; the diff runs {len(patch):,} characters.\n"


def _section(placed: PlacedChange) -> str:
    change = placed.change
    header = f"diff --git a/{placed.path} b/{placed.path}\n"
    before, after = change.before or b"", change.after or b""
    body = unified_patch(placed.path, before, after)
    if body is None:
        return header + (
            f"Binary files a/{placed.path} and b/{placed.path} differ "
            + f"({len(before):,} → {len(after):,} bytes)\n"
        )
    if change.status == "added":
        body = body.replace(f"--- a/{placed.path}", "--- /dev/null", 1)
    elif change.status == "deleted":
        body = body.replace(f"+++ b/{placed.path}", "+++ /dev/null", 1)
    return header + (body if body.endswith("\n") else body + "\n")
