"""The operator's memory as files: one ``<slug>.md`` per memory in a folder the agent's
computer mounts at ``~/memory``.

A memory file is Markdown with a small frontmatter::

    ---
    description: One line naming what the memory says
    pinned: true
    ---
    The memory itself.

``MEMORY.md`` in the same folder is the index the agent keeps; it is not a memory.

The folder is writable from the VM, so every read here goes through
:func:`services.home.within.read_within`, which follows no link, and every write lands by
renaming a fresh file over the name, which replaces a planted link rather than writing
through it.
"""

from __future__ import annotations

import os
import re
import secrets
import stat
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from services.home.within import read_within

INDEX = "MEMORY.md"
SUFFIX = ".md"
_SLUG_CHARS = re.compile(r"[^a-z0-9]+")
_MAX_SLUG = 60
#: Past this a file is not read as a memory: memory is for facts, not documents.
MAX_MEMORY_BYTES = 64_000


@dataclass(frozen=True, slots=True)
class MemoryFile:
    """One memory file as read from the folder."""

    name: str
    content: str
    #: As the frontmatter states it; None reads as the content's first line.
    description: str | None
    pinned: bool
    modified: datetime
    created: datetime


def parse(text: str) -> tuple[str, str | None, bool]:
    """``(content, description, pinned)`` from a memory file's text."""
    if not text.startswith("---\n"):
        return text.strip(), None, False
    end = text.find("\n---", 4)
    if end < 0:
        return text.strip(), None, False
    description: str | None = None
    pinned = False
    for line in text[4:end].splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue
        match key.strip().lower():
            case "description":
                description = value.strip().strip("\"'") or None
            case "pinned":
                pinned = value.strip().lower() in ("true", "yes", "1")
            case _:
                pass
    rest = text[end + 4 :]
    return rest.removeprefix("\n").strip(), description, pinned


def render(content: str, description: str | None, pinned: bool) -> str:
    """A memory file's text."""
    head = ["---"]
    if description:
        head.append(f"description: {' '.join(description.split())}")
    head.append(f"pinned: {'true' if pinned else 'false'}")
    head.append("---")
    return "\n".join(head) + "\n" + content.strip() + "\n"


def slug_for(text: str) -> str:
    """A file stem for a memory from its description or first line."""
    words = _SLUG_CHARS.sub("-", text.lower()).strip("-")
    return words[:_MAX_SLUG].rstrip("-") or "memory"


class MemoryFolder:
    """The memory files under one host folder."""

    def __init__(self, root: Path) -> None:
        self._root: Path = root

    @property
    def root(self) -> Path:
        return self._root

    def ensure(self) -> Path:
        self._root.mkdir(parents=True, exist_ok=True)
        return self._root

    def names(self) -> list[str]:
        """Every memory file's name, sorted: regular ``.md`` files other than the index."""
        try:
            entries = list(os.scandir(self._root))
        except FileNotFoundError:
            return []
        return sorted(
            entry.name
            for entry in entries
            if entry.name.endswith(SUFFIX)
            and entry.name != INDEX
            and not entry.name.startswith(".")
            and entry.is_file(follow_symlinks=False)
        )

    def stamp(self, name: str) -> datetime | None:
        """When ``name`` last changed, or None when it is no longer a regular file."""
        try:
            info = os.lstat(self._root / name)
        except OSError:
            return None
        return _time(info.st_mtime_ns) if stat.S_ISREG(info.st_mode) else None

    def read(self, name: str) -> MemoryFile | None:
        """The memory ``name``, or None when it can't be read as one."""
        found = read_within(self._root, name)
        if found is None:
            return None
        data, info = found
        if len(data) > MAX_MEMORY_BYTES:
            return None
        content, description, pinned = parse(data.decode("utf-8", errors="replace"))
        birth = getattr(info, "st_birthtime_ns", None)
        return MemoryFile(
            name=name,
            content=content,
            description=description,
            pinned=pinned,
            modified=_time(info.st_mtime_ns),
            created=_time(birth) if isinstance(birth, int) else _time(info.st_mtime_ns),
        )

    def index(self) -> str | None:
        """The agent's ``MEMORY.md``, or None."""
        found = read_within(self._root, INDEX)
        return found[0].decode("utf-8", errors="replace") if found is not None else None

    def free_name(self, text: str) -> str:
        """An unused file name for a memory described by ``text``."""
        stem = slug_for(text)
        taken = set(self.names())
        name = f"{stem}{SUFFIX}"
        n = 2
        while name in taken or name == INDEX or (self._root / name).exists():
            name = f"{stem}-{n}{SUFFIX}"
            n += 1
        return name

    def write(self, name: str, text: str) -> datetime:
        """Put ``text`` at ``name``, replacing what is there; returns its new stamp."""
        root = self.ensure()
        temp = root / f".{name}.{secrets.token_hex(4)}.tmp"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            _ = file.write(text)
        os.replace(temp, root / name)
        return _time(os.lstat(root / name).st_mtime_ns)

    def remove(self, name: str) -> None:
        try:
            (self._root / name).unlink()
        except FileNotFoundError:
            pass


def is_file_id(memory_id: str) -> bool:
    """Whether ``memory_id`` names a memory file, as every memory's id does once read."""
    return memory_id.endswith(SUFFIX) and "/" not in memory_id and memory_id != INDEX


def _time(ns: int) -> datetime:
    """``ns`` to the microsecond, exactly, so a stamp read back from the index compares."""
    whole = datetime.fromtimestamp(ns // 1_000_000_000, UTC)
    return whole.replace(microsecond=(ns // 1_000) % 1_000_000)
