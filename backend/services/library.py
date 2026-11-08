"""The published library as files: what the operator published, written out where the
agent's computer mounts it read-only (``~/skills`` and the like).

The sealed stores stay the record and the trust boundary; these folders are a projection
of them, rewritten in place when what is published changes. In place, file by file,
because a running VM holds the folder mounted: replacing the folder itself would leave the
mount on the old one.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from services.sandbox.base import SandboxError, contained_path

#: One published item: its folder name, and its files by path within it.
type Bundles = Mapping[str, Sequence[tuple[str, bytes]]]

#: What a draft can be, one folder each under the drafts folder.
DRAFT_KINDS = ("skills", "agents", "plugins", "routines")


@dataclass(frozen=True, slots=True)
class LibraryFolders:
    """Where the published library is written out, and where the agent drafts."""

    library: Path
    drafts: Path

    @property
    def skills(self) -> Path:
        return self.library / "skills"

    def ensure_drafts(self) -> Path:
        for kind in DRAFT_KINDS:
            (self.drafts / kind).mkdir(parents=True, exist_ok=True)
        return self.drafts


def sync_tree(root: Path, bundles: Bundles) -> None:
    """Make ``root`` hold exactly ``bundles``: one folder per name, each with its files.

    Only what changed is written, and anything else under ``root`` is removed. A name or a
    path that would land outside its folder is skipped.
    """
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    wanted: dict[Path, bytes] = {}
    for name, files in bundles.items():
        try:
            folder = contained_path(root, name)
        except SandboxError:
            continue
        for rel, data in files:
            try:
                wanted[contained_path(folder, rel)] = data
            except SandboxError:
                continue
    for path, data in wanted.items():
        if path.is_file() and not path.is_symlink() and path.read_bytes() == data:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.is_dir():
            _remove(path)
        _ = path.write_bytes(data)
    keep_dirs = {parent for path in wanted for parent in path.parents if parent != root}
    for current, dirs, files in os.walk(root, topdown=False):
        here = Path(current)
        for name in files:
            path = here / name
            if path not in wanted:
                path.unlink()
        for name in dirs:
            path = here / name
            if path.is_symlink():
                path.unlink()
            elif path not in keep_dirs:
                _remove(path)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
