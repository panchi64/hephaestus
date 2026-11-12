"""Skills the agent drafts in ``~/drafts/skills/<name>/``, and publishing one.

A draft is a folder the agent's computer can write, so it is read here with no link
followed (``services/home/reads.py``). Publishing is the operator's act: it puts the draft
into the store as a published skill, replacing the stored skill of the same name, and
removes the draft.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from core.exceptions import NotFoundError, SkillValidationError
from services.draft_review import (
    DraftReview,
    ReviewField,
    discard_published,
    draft_digest,
    ordered,
    require_digest,
)
from services.library import FolderDrafts, LibraryFolders
from services.skills.bundle import (
    BUNDLE_MAX_BYTES,
    SKILL_FILE,
    ParsedSkill,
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
        self._folders: FolderDrafts = FolderDrafts(
            folders.drafts, "skills", max_bytes=BUNDLE_MAX_BYTES
        )

    def list(self) -> list[SkillDraft]:
        drafts: list[SkillDraft] = []
        for name in self._folders.names():
            try:
                bundle = self.read(name)
                parsed = parse_draft(name, bundle)
            except (NotFoundError, SkillValidationError, UnicodeDecodeError) as exc:
                drafts.append(SkillDraft(name, None, str(exc), 0))
                continue
            drafts.append(SkillDraft(name, parsed.description, None, len(bundle)))
        return drafts

    def read(self, name: str) -> dict[str, bytes]:
        """The draft's files by path within it, ``SKILL.md`` among them.

        Raises:
            NotFoundError: there is no such draft, it is over the bundle size limit, or it
                has no ``SKILL.md``.
        """
        files = self._folders.read(name)
        if SKILL_FILE not in files:
            raise NotFoundError(f"the draft {name!r} has no {SKILL_FILE}")
        return files

    def discard(self, name: str) -> None:
        self._folders.discard(name)


def parse_draft(name: str, bundle: dict[str, bytes]) -> ParsedSkill:
    """The draft's skill, which must be named as its folder is: the operator publishes what
    the list showed them, and nothing else.

    Raises:
        SkillValidationError: ``SKILL.md`` is no valid skill, or names another.
        UnicodeDecodeError: ``SKILL.md`` is not UTF-8.
    """
    parsed = parse_skill_md(bundle[SKILL_FILE].decode("utf-8"))
    if parsed.name != name:
        raise SkillValidationError(
            "name", f"{SKILL_FILE} names {parsed.name!r}, but its folder is {name!r}"
        )
    return parsed


def _parsed(name: str, bundle: dict[str, bytes]) -> ParsedSkill:
    try:
        return parse_draft(name, bundle)
    except UnicodeDecodeError:
        raise SkillValidationError("bundle", f"{SKILL_FILE} is not UTF-8 text") from None


def review_skill_draft(drafts: SkillDrafts, name: str) -> DraftReview:
    """The draft ``name`` as the operator reviews it before publishing.

    Raises:
        NotFoundError: there is no such draft.
        SkillValidationError: it is no valid skill.
    """
    bundle = drafts.read(name)
    parsed = _parsed(name, bundle)
    fields = [ReviewField("Description", parsed.description)]
    if parsed.allowed_tools:
        fields.append(ReviewField("Allowed tools", tuple(parsed.allowed_tools)))
    return DraftReview(
        name, draft_digest(bundle), ordered(fields), parsed.body, tuple(sorted(bundle))
    )


async def publish_draft(
    store: SkillStore, drafts: SkillDrafts, owner_id: str, name: str, digest: str
) -> SkillView:
    """Publish the draft ``name``, replacing a stored skill of the same name, and remove it.

    Raises:
        StaleDraftError: the draft is no longer the one reviewed under ``digest``.
        SkillValidationError: it is no valid skill.
    """
    bundle = await asyncio.to_thread(drafts.read, name)
    require_digest(name, draft_digest(bundle), digest)
    parsed = _parsed(name, bundle)
    try:
        existing = await store.get_by_name(owner_id, parsed.name)
    except NotFoundError:
        files = [(rel, data) for rel, data in bundle.items() if rel != SKILL_FILE]
        view, _ = await store.import_bundle(owner_id, write_bundle(parsed, files), f"{name}.zip")
    else:
        view = await store.restore_snapshot(owner_id, existing.id, bundle)
    published = await store.set_published(owner_id, view.id, True)
    await discard_published(drafts.discard, name)
    return published
