"""Skills the agent drafts in ``~/drafts/skills/<name>/``, and publishing one.

A draft is a folder the agent's computer can write, so it is read here with no link
followed (``services/home/reads.py``). Publishing is the operator's act: it puts the draft
into the store as a published skill, replacing the stored skill of the same name, and
removes the draft.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from core.exceptions import NotFoundError, SkillValidationError
from services.home.reads import read_within
from services.library import LibraryFolders
from services.skills.bundle import (
    BUNDLE_MAX_BYTES,
    SKILL_FILE,
    normalize_dir_name,
    parse_skill_md,
    write_bundle,
)
from services.skills.store import SkillStore, SkillView


@dataclass(frozen=True, slots=True)
class SkillDraft:
    """One draft folder: its name, and its description or why it can't be published."""

    name: str
    description: str | None
    problem: str | None
    file_count: int


class SkillDrafts:
    """The skill drafts in the drafts folder."""

    def __init__(self, folders: LibraryFolders) -> None:
        self._root: Path = folders.drafts / "skills"

    def list(self) -> list[SkillDraft]:
        try:
            entries = sorted(os.scandir(self._root), key=lambda e: e.name)
        except FileNotFoundError:
            return []
        drafts: list[SkillDraft] = []
        for entry in entries:
            if entry.name.startswith(".") or not entry.is_dir(follow_symlinks=False):
                continue
            try:
                bundle = self.read(entry.name)
                parsed = parse_skill_md(bundle[SKILL_FILE].decode("utf-8"))
            except (NotFoundError, SkillValidationError, UnicodeDecodeError) as exc:
                drafts.append(SkillDraft(entry.name, None, str(exc), 0))
                continue
            drafts.append(SkillDraft(entry.name, parsed.description, None, len(bundle)))
        return drafts

    def read(self, name: str) -> dict[str, bytes]:
        """The draft's files by path within it, ``SKILL.md`` among them.

        Raises:
            NotFoundError: there is no such draft, or it has no ``SKILL.md``.
            SkillValidationError: the draft is over the bundle size limit.
        """
        folder = self._folder(name)
        files: dict[str, bytes] = {}
        total = 0
        for current, dirs, names in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for file_name in names:
                rel = os.path.relpath(Path(current) / file_name, folder)
                found = read_within(folder, rel)
                if found is None:
                    continue
                total += len(found[0])
                if total > BUNDLE_MAX_BYTES:
                    raise SkillValidationError("bundle", "the draft is over the bundle size limit")
                files[rel] = found[0]
        if SKILL_FILE not in files:
            raise NotFoundError(f"the draft {name!r} has no {SKILL_FILE}")
        return files

    def discard(self, name: str) -> None:
        shutil.rmtree(self._folder(name))

    def _folder(self, name: str) -> Path:
        if name != normalize_dir_name(name) or name.startswith("."):
            raise NotFoundError(f"no skill draft named {name!r}")
        folder = self._root / name
        if folder.is_symlink() or not folder.is_dir():
            raise NotFoundError(f"no skill draft named {name!r}")
        return folder


async def publish_draft(
    store: SkillStore, drafts: SkillDrafts, owner_id: str, name: str
) -> SkillView:
    """Publish the draft ``name``, replacing a stored skill of the same name, and remove it."""
    bundle = await asyncio.to_thread(drafts.read, name)
    parsed = parse_skill_md(bundle[SKILL_FILE].decode("utf-8"))
    try:
        existing = await store.get_by_name(owner_id, parsed.name)
    except NotFoundError:
        files = [(rel, data) for rel, data in bundle.items() if rel != SKILL_FILE]
        view, _ = await store.import_bundle(owner_id, write_bundle(parsed, files), f"{name}.zip")
    else:
        view = await store.restore_snapshot(owner_id, existing.id, bundle)
    published = await store.set_published(owner_id, view.id, True)
    await asyncio.to_thread(drafts.discard, name)
    return published
