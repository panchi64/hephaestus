"""A snapshot of a folder the VM can write, and putting it back, following no link.

The agent can swap any file or folder under it for a link to a host path, so every read,
write and removal goes through ``services/home/within.py``'s fd chain.
"""

from __future__ import annotations

import io
import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from services.home.within import (
    Entry,
    copy_into,
    list_within,
    read_file,
    read_within,
    remove_within,
)


@dataclass(frozen=True, slots=True)
class Saved:
    data: bytes
    mode: int


def is_real_dir(path: Path) -> bool:
    """``path`` is a folder itself, not a link to one."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _walk(root: Path, rel: str = "") -> Iterator[tuple[str, Entry]]:
    """Every entry under ``rel``, a folder before what it holds; links are not entered."""
    for entry in list_within(root, rel):
        path = f"{rel}/{entry.name}" if rel else entry.name
        yield path, entry
        if entry.is_dir:
            yield from _walk(root, path)


def snapshot(root: Path) -> dict[str, Saved]:
    """Every regular file under ``root``, by its POSIX path relative to it."""
    out: dict[str, Saved] = {}
    for path, entry in _walk(root):
        if entry.size is not None:
            data, info = read_file(root, path)
            out[path] = Saved(data, stat.S_IMODE(info.st_mode))
    return out


def _folders(paths: Iterator[str]) -> set[str]:
    return {"/".join(p.split("/")[:n]) for p in paths for n in range(1, p.count("/") + 1)}


def restore(root: Path, saved: dict[str, Saved]) -> None:
    """Make ``root`` hold exactly ``saved``: anything else is removed, a link included,
    and a changed or missing file is written afresh in place of whatever stands there."""
    keep = _folders(iter(saved))
    removed: list[str] = []
    for path, entry in list(_walk(root)):
        if any(path.startswith(f"{r}/") for r in removed):
            continue
        unwanted = path not in keep if entry.is_dir else path not in saved or entry.size is None
        if unwanted:
            remove_within(root, path)
            removed.append(path)
    for path, file in saved.items():
        found = read_within(root, path)
        if found is None or found[0] != file.data:
            copy_into(root, path, io.BytesIO(file.data), file.mode)
