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
from collections import OrderedDict
from collections.abc import Generator, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePosixPath

from services.revisions import unified_patch

#: Conversations and files per conversation held; the least recently used goes past these.
_MAX_CONVERSATIONS = 256
_MAX_FILES = 200
#: Past this a file's text is not kept, so an outside change to it is named without a diff.
_MAX_KEPT_BYTES = 256_000
#: The most of one file's diff, and of all of them, a notice carries.
_NOTICE_FILE_CHARS = 4_000
_NOTICE_CHARS = 12_000


def content_hash(data: bytes) -> str:
    """The hash the harness file tools report and check `expected_hash` against."""
    return hashlib.sha256(data).hexdigest()[:12]


def read_within(root: Path, rel: str) -> tuple[bytes, os.stat_result] | None:
    """The bytes and status of the regular file at ``rel`` under ``root``, or None when
    something on the way is a link, it is not a regular file, or it can't be read.

    Each folder is opened from the one before with no link followed, so a folder swapped
    for a link between a check and the read can't redirect it either.
    """
    parts = _parts(rel)
    if not parts:
        return None
    try:
        with folder_within(root, parts[:-1]) as folder:
            # Non-blocking, so a FIFO planted in place of the file can't hold the open.
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    return None
                with os.fdopen(os.dup(fd), "rb") as file:
                    return file.read(), info
            finally:
                os.close(fd)
    except OSError:
        return None


def files_within(root: Path, rel: str) -> list[str]:
    """The names of the regular files directly in the folder at ``rel`` under ``root``,
    sorted; empty when something on the way is a link or it can't be read."""
    parts = _parts(rel)
    if parts is None:
        return []
    try:
        with folder_within(root, parts) as fd, os.scandir(fd) as entries:
            return sorted(e.name for e in entries if e.is_file(follow_symlinks=False))
    except OSError:
        return []


@contextmanager
def folder_within(root: Path, parts: Sequence[str]) -> Generator[int]:
    """The fd of the folder at ``parts`` under ``root``, each folder opened from the one
    before with no link followed. Raises ``OSError`` when one is missing or a link."""
    opened: list[int] = []
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        opened.append(fd)
        for part in parts:
            fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            opened.append(fd)
        yield fd
    finally:
        for fd in opened:
            os.close(fd)


def _parts(rel: str) -> tuple[str, ...] | None:
    parts = PurePosixPath(rel).parts
    if any(part in ("", ".", "..", "/") for part in parts):
        return None
    return parts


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


class FileReads:
    """Every conversation's last-seen file versions, keyed by host path."""

    def __init__(self) -> None:
        self._by_key: OrderedDict[str, OrderedDict[Path, Seen]] = OrderedDict()

    def saw(self, key: str, root: Path, rel: str, path: str, reported: str) -> None:
        """Record that the agent now knows ``rel`` under ``root`` (``path`` in its home) as
        the version whose hash a tool ``reported``. Left unrecorded when the file there
        now is another, or is reached through a link, so it is read again."""
        found = read_within(root, rel)
        if found is None or content_hash(found[0]) != reported:
            return
        data = found[0]
        files = self._files(key)
        host = root / rel
        files[host] = self._seen(path, root, rel, data, found[1])
        files.move_to_end(host)
        while len(files) > _MAX_FILES:
            _ = files.popitem(last=False)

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
                files[host] = _stale(seen)

    async def outside_changes_notice(self, key: str) -> str | None:
        """A notice of the files the agent read that someone else changed since, each with
        its diff, or None for none.

        Each is recorded afresh so it is reported once. One whose whole diff the notice
        shows may then be edited; any other must be read again first.
        """
        files = self._by_key.get(key)
        if not files:
            return None
        lines: list[str] = []
        budget = _NOTICE_CHARS
        for host, seen in list(files.items()):
            if seen.stale:
                continue
            now = await asyncio.to_thread(_current, seen)
            if now is _Now.UNCHANGED:
                continue
            if now is _Now.GONE:
                del files[host]
                lines.append(f"{seen.path} was deleted.")
                continue
            if now is _Now.UNREADABLE:
                files[host] = _stale(seen)
                lines.append(f"{seen.path} changed; read it again before editing it.")
                continue
            data, info = now
            fresh = self._seen(seen.path, seen.root, seen.rel, data, info)
            if fresh.hash == seen.hash:
                files[host] = fresh
                continue
            patch = unified_patch(seen.path, seen.text, data) if seen.text is not None else None
            shown = patch is not None and len(patch) <= min(budget, _NOTICE_FILE_CHARS)
            files[host] = fresh if shown else _stale(fresh)
            if shown and patch is not None:
                budget -= len(patch)
                lines.append(f"{seen.path}:\n```diff\n{patch.rstrip()}\n```")
            else:
                lines.append(f"{seen.path} changed; read it again before editing it.")
        if not lines:
            return None
        lead = (
            "Files you read were changed by someone else (the operator, or a process running "
            + "beside you) since you last saw them. Work from these versions."
        )
        return "\n\n".join((lead, *lines))

    @staticmethod
    def _seen(path: str, root: Path, rel: str, data: bytes, info: os.stat_result) -> Seen:
        return Seen(
            path=path,
            root=root,
            rel=rel,
            hash=content_hash(data),
            text=data if len(data) <= _MAX_KEPT_BYTES else None,
            mtime_ns=info.st_mtime_ns,
            size=info.st_size,
        )

    def _files(self, key: str) -> OrderedDict[Path, Seen]:
        files = self._by_key.get(key)
        if files is None:
            files = self._by_key[key] = OrderedDict()
        self._by_key.move_to_end(key)
        while len(self._by_key) > _MAX_CONVERSATIONS:
            _ = self._by_key.popitem(last=False)
        return files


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
