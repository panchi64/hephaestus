"""The version of each file an agent last saw, per conversation.

An edit lands only on the text the agent read: a file it never read, or one changed since,
is refused until it reads it again. A change it didn't make, by the operator or a process
running beside it, reaches it as a notice before its next request, with the diff.

In memory only: after a restart an agent reads a file again before editing it.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

#: Conversations and files per conversation held; the least recently used goes past these.
_MAX_CONVERSATIONS = 256
_MAX_FILES = 200
#: Past this a file's text is not kept, so an outside change to it is named without a diff.
_MAX_KEPT_BYTES = 256_000


def content_hash(data: bytes) -> str:
    """The hash the harness file tools report and check `expected_hash` against."""
    return hashlib.sha256(data).hexdigest()[:12]


@dataclass(frozen=True, slots=True)
class Seen:
    """One file as the agent last saw it."""

    path: str
    hash: str
    text: bytes | None
    mtime_ns: int
    size: int
    #: The agent's own command changed it since; it reads it again before editing.
    stale: bool = False


@dataclass(frozen=True, slots=True)
class OutsideChange:
    """A file the agent had read that someone else changed."""

    path: str
    before: bytes | None
    #: None when the file is gone.
    after: bytes | None


class FileReads:
    """Every conversation's last-seen file versions, keyed by host path."""

    def __init__(self) -> None:
        self._by_key: OrderedDict[str, OrderedDict[Path, Seen]] = OrderedDict()

    def saw(self, key: str, host: Path, path: str, data: bytes) -> None:
        """Record ``data`` as what the agent now knows ``host`` (``path`` in its home) holds."""
        try:
            info = host.stat()
        except OSError:
            return
        files = self._files(key)
        files[host] = Seen(
            path=path,
            hash=content_hash(data),
            text=data if len(data) <= _MAX_KEPT_BYTES else None,
            mtime_ns=info.st_mtime_ns,
            size=info.st_size,
        )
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
                files[host] = Seen(seen.path, seen.hash, seen.text, 0, -1, stale=True)

    async def outside_changes(self, key: str) -> list[OutsideChange]:
        """The files the agent read that changed since without its doing, each recorded
        afresh so it is reported once and may then be edited."""
        files = self._by_key.get(key)
        if not files:
            return []
        changes: list[OutsideChange] = []
        for host, seen in list(files.items()):
            if seen.stale:
                continue
            now = await asyncio.to_thread(_current, host, seen)
            if now is None:
                continue
            data, info = now
            if data is None:
                del files[host]
                changes.append(OutsideChange(seen.path, seen.text, None))
                continue
            fresh = Seen(
                path=seen.path,
                hash=content_hash(data),
                text=data if len(data) <= _MAX_KEPT_BYTES else None,
                mtime_ns=info[0],
                size=info[1],
            )
            files[host] = fresh
            if fresh.hash != seen.hash:
                changes.append(OutsideChange(seen.path, seen.text, data))
        return changes

    def _files(self, key: str) -> OrderedDict[Path, Seen]:
        files = self._by_key.get(key)
        if files is None:
            files = self._by_key[key] = OrderedDict()
        self._by_key.move_to_end(key)
        while len(self._by_key) > _MAX_CONVERSATIONS:
            _ = self._by_key.popitem(last=False)
        return files


def _current(host: Path, seen: Seen) -> tuple[bytes | None, tuple[int, int]] | None:
    """What ``host`` holds now and its time and size, or None when those say it is
    unchanged or it can't be read; the bytes are None for a file that is gone."""
    try:
        info = host.stat()
    except FileNotFoundError:
        return None, (0, 0)
    except OSError:
        return None
    if (info.st_mtime_ns, info.st_size) == (seen.mtime_ns, seen.size):
        return None
    try:
        return host.read_bytes(), (info.st_mtime_ns, info.st_size)
    except OSError:
        return None
