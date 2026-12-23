"""The version of each file an agent last saw, per conversation.

An edit lands only on the text the agent read: a file it never read, or one changed since,
is refused until it reads it again. A change it didn't make, by the operator or a process
running beside it, reaches it as a notice before its next request, with the diff.

Every read here is of a folder the VM can write, so it goes through :func:`read_within`,
which follows no link: a file swapped for a link to a host path would otherwise hand that
path's contents to the agent in a notice.

In memory only: after a restart an agent reads a file again before editing it.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from core.bounded import BoundedDict
from services.revisions import unified_patch
from services.vm.guest_writes import GuestWrites

from .within import read_within

#: Conversations and files per conversation held; the least recently recorded goes past these.
_MAX_CONVERSATIONS = 256
_MAX_FILES = 200
#: Past this a file's text is not kept, so an outside change to it is named without a diff.
_MAX_KEPT_BYTES = 256_000
#: The most of one file's diff, and of all of them, a notice carries.
_NOTICE_FILE_CHARS = 4_000
_NOTICE_CHARS = 12_000

#: Each group's heading, by whether an agent wrote it (None: can't tell).
_CHANGED_BY: dict[bool | None, str] = {
    False: (
        "The operator changed files you read since you last saw them. Work from these "
        + "versions."
    ),
    True: (
        "Processes on a machine, yours or another agent's, changed files you read since "
        + "you last saw them. Work from these versions."
    ),
    None: (
        "Files you read were changed since you last saw them, by the operator or by an "
        + "agent's work, yours or another's. Work from these versions."
    ),
}


def content_hash(data: bytes) -> str:
    """The hash the harness file tools report and check `expected_hash` against."""
    return hashlib.sha256(data).hexdigest()[:12]


@dataclass(frozen=True, slots=True)
class Seen:
    """One file as the agent last saw it."""

    path: str
    root: Path
    rel: str
    hash: str
    text: bytes | None
    mtime_ns: int
    size: int
    #: Changed since in a way the agent hasn't seen; it reads it again before editing.
    stale: bool = False
    #: The file it was, so a name pointed at another file is told from an edit.
    inode: int = 0
    #: The machines' write log number taken before it was read
    #: (``services/vm/guest_writes.py``).
    seq: int = 0


class FileReads:
    """Every conversation's last-seen file versions, keyed by host path."""

    def __init__(self) -> None:
        self._by_key: BoundedDict[str, BoundedDict[Path, Seen]] = BoundedDict(_MAX_CONVERSATIONS)

    def saw(
        self, key: str, root: Path, rel: str, path: str, reported: str, *, seq: int = 0
    ) -> None:
        """Record that the agent now knows ``rel`` under ``root`` (``path`` in its home) as
        the version whose hash a tool ``reported``, as of write log number ``seq``. Left
        unrecorded when the file there now is another, or is reached through a link, so
        it is read again."""
        found = read_within(root, rel)
        if found is None or content_hash(found[0]) != reported:
            return
        data = found[0]
        files = self._files(key)
        host = root / rel
        files[host] = self._seen(path, root, rel, data, found[1], seq)

    def last(self, key: str, host: Path) -> Seen | None:
        files = self._by_key.get(key)
        return files.get(host) if files is not None else None

    def changed_by_agent(self, key: str, hosts: Iterable[Path]) -> None:
        """The agent's own command changed these; an edit waits for a fresh read."""
        files = self._by_key.get(key)
        if files is None:
            return
        for host in hosts:
            seen = files.get(host)
            if seen is not None:
                files.replace(host, _stale(seen))

    async def outside_changes_notice(
        self, key: str, writes: GuestWrites | None = None
    ) -> str | None:
        """A notice of the files the agent read that changed since without it, each with its
        diff, grouped by who changed it, or None for none.

        A file a machine's process wrote is an agent's work; one no agent wrote is the
        operator's; one ``writes`` can't vouch for (or every one, without ``writes``) is
        named as either.
        Each is recorded afresh so it is reported once. One whose whole diff the notice
        shows may then be edited; any other must be read again first.
        """
        files = self._by_key.get(key)
        if not files:
            return None
        # Taken before the reads: a write landing during them falls in the next window too.
        start = writes.seq() if writes is not None else 0
        found: list[tuple[Path, Seen, _Now | tuple[bytes, os.stat_result]]] = []
        for host, seen in list(files.items()):
            if seen.stale:
                continue
            now = await asyncio.to_thread(_current, seen)
            if now is not _Now.UNCHANGED:
                found.append((host, seen, now))
        if not found:
            return None
        # Read after the files, so every write a machine made before they were read is in.
        settled = await writes.settle(host for host, _, _ in found) if writes is not None else 0
        # The operator's changes lead.
        groups: dict[bool | None, list[str]] = {False: [], True: [], None: []}
        budget = _NOTICE_CHARS
        for host, seen, now in found:
            inode = now[1].st_ino if isinstance(now, tuple) else 0
            by_machine = (
                writes.wrote(host, seen.seq, settled, inode=inode, replaced=inode != seen.inode)
                if writes is not None
                else None
            )
            line: str | None
            if now is _Now.GONE:
                del files[host]
                line = f"{seen.path} was deleted."
            elif isinstance(now, _Now):
                _keep(files, host, _stale(seen))
                line = f"{seen.path} changed; read it again before editing it."
            else:
                data, info = now
                fresh = self._seen(seen.path, seen.root, seen.rel, data, info, start)
                if fresh.hash == seen.hash:
                    _keep(files, host, fresh)
                    continue
                patch = unified_patch(seen.path, seen.text, data) if seen.text else None
                shown = patch is not None and len(patch) <= min(budget, _NOTICE_FILE_CHARS)
                _keep(files, host, fresh if shown else _stale(fresh))
                if shown and patch is not None:
                    budget -= len(patch)
                    line = f"{seen.path}:\n```diff\n{patch.rstrip()}\n```"
                else:
                    line = f"{seen.path} changed; read it again before editing it."
            groups[by_machine].append(line)
        sections = [
            "\n\n".join((_CHANGED_BY[who], *lines)) for who, lines in groups.items() if lines
        ]
        return "\n\n".join(sections) if sections else None

    @staticmethod
    def _seen(path: str, root: Path, rel: str, data: bytes, info: os.stat_result, seq: int) -> Seen:
        return Seen(
            path=path,
            root=root,
            rel=rel,
            hash=content_hash(data),
            text=data if len(data) <= _MAX_KEPT_BYTES else None,
            mtime_ns=info.st_mtime_ns,
            size=info.st_size,
            inode=info.st_ino,
            seq=seq,
        )

    def _files(self, key: str) -> BoundedDict[Path, Seen]:
        files = self._by_key.get(key)
        if files is None:
            files = BoundedDict[Path, Seen](_MAX_FILES)
        self._by_key[key] = files
        return files


def _keep(files: BoundedDict[Path, Seen], host: Path, seen: Seen) -> None:
    """Update ``host`` in place, or record it anew if it was evicted during an await."""
    if host in files:
        files.replace(host, seen)
    else:
        files[host] = seen


def _stale(seen: Seen) -> Seen:
    return Seen(seen.path, seen.root, seen.rel, seen.hash, seen.text, 0, -1, stale=True)


class _Now(Enum):
    UNCHANGED = "unchanged"
    GONE = "gone"
    UNREADABLE = "unreadable"


def _current(seen: Seen) -> tuple[bytes, os.stat_result] | _Now:
    """What the file holds now with its status, or a marker: unchanged by time and size,
    gone, or no longer a regular file reached through no link."""
    host = seen.root / seen.rel
    try:
        info = host.lstat()
    except FileNotFoundError:
        return _Now.GONE
    except OSError:
        return _Now.UNREADABLE
    if stat.S_ISREG(info.st_mode) and (info.st_mtime_ns, info.st_size) == (
        seen.mtime_ns,
        seen.size,
    ):
        return _Now.UNCHANGED
    found = read_within(seen.root, seen.rel)
    return found if found is not None else _Now.UNREADABLE
