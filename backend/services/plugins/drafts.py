"""Plugins as files: the published ones written to ``~/plugins``, and the drafts the agent
writes in ``~/drafts/plugins/<name>/``, one folder per plugin with ``plugin.yaml`` at its
root.

Publishing a draft is the operator's act: it becomes the plugin's published version,
replacing what was there, and the draft is removed.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from core.exceptions import NotFoundError, PluginValidationError
from services.draft_review import (
    DraftReview,
    ReviewField,
    discard_published,
    draft_digest,
    ordered,
    require_digest,
)
from services.library import FolderDrafts, LibraryFolders, LibraryWriter, sync_tree
from services.plugins.manifest import BUNDLE_MAX_BYTES, PluginManifest, validate_files
from services.plugins.store import PluginStore, PluginView
from services.revisions import Bundle


@dataclass(frozen=True, slots=True)
class PluginDraft:
    """One draft folder: its name, and its description or why it can't be published."""

    name: str
    description: str | None
    problem: str | None


class PluginDrafts:
    """The plugin drafts in the drafts folder."""

    def __init__(self, folders: LibraryFolders) -> None:
        self._folders: FolderDrafts = FolderDrafts(
            folders.drafts, "plugins", max_bytes=BUNDLE_MAX_BYTES
        )

    def list(self) -> list[PluginDraft]:
        drafts: list[PluginDraft] = []
        for name in self._folders.names():
            try:
                manifest, _ = self.checked(name)
            except (NotFoundError, PluginValidationError) as exc:
                drafts.append(PluginDraft(name, None, str(exc)))
                continue
            drafts.append(PluginDraft(name, manifest.description, None))
        return drafts

    def checked(self, name: str) -> tuple[PluginManifest, Bundle]:
        """The draft ``name`` with its manifest, which must name the same plugin: the
        operator publishes what the list showed them, and nothing else.

        Raises:
            NotFoundError: there is no such draft.
            PluginValidationError: the draft is no valid plugin, or names another.
        """
        files = self._folders.read(name)
        manifest = validate_files(files)
        if manifest.name != name:
            raise PluginValidationError(
                "name", f"plugin.yaml names {manifest.name!r}, but its folder is {name!r}"
            )
        return manifest, files

    def find(self, name: str) -> tuple[PluginManifest, Bundle] | None:
        """The draft ``name`` with its manifest, or None when there is no such draft.

        Raises:
            PluginValidationError: the draft is there but is no valid plugin.
        """
        try:
            return self.checked(name)
        except NotFoundError:
            return None

    def discard(self, name: str) -> None:
        self._folders.discard(name)


def review_plugin_draft(drafts: PluginDrafts, name: str) -> DraftReview:
    """The draft ``name`` as the operator reviews it before publishing.

    Raises:
        NotFoundError: there is no such draft.
        PluginValidationError: it is no valid plugin, or names another.
    """
    manifest, files = drafts.checked(name)
    fields = [ReviewField("Description", manifest.description)]
    if manifest.egress:
        fields.append(ReviewField("Reaches hosts", manifest.egress, risky=True))
    if manifest.secrets:
        sent = tuple(f"{secret} → {host}" for secret, host in sorted(manifest.secrets.items()))
        fields.append(ReviewField("Sends secrets", sent, risky=True))
    unasked = tuple(tool.name for tool in manifest.tools if tool.sensitivity == "read")
    if unasked:
        fields.append(ReviewField("Tools that run without asking", unasked, risky=True))
    if manifest.tools:
        tools = tuple(f"{tool.name} ({tool.sensitivity})" for tool in manifest.tools)
        fields.append(ReviewField("Tools", tools))
    for key, items in manifest.described().items():
        names = tuple(str(item.get("name") or item.get("id") or key) for item in items)
        fields.append(ReviewField(f"Contributes {key}", names))
    return DraftReview(
        name, draft_digest(files), ordered(fields), manifest.description, tuple(sorted(files))
    )


async def publish_plugin_draft(
    store: PluginStore, drafts: PluginDrafts, owner_id: str, name: str, digest: str
) -> PluginView:
    """Publish the draft ``name`` as that plugin's version, and remove the draft.

    Raises:
        StaleDraftError: the draft is no longer the one reviewed under ``digest``.
        PluginValidationError: the draft is no valid plugin, names another, or the plugin
            holds a draft of the operator's own that publishing would overwrite.
    """
    manifest, files = await asyncio.to_thread(drafts.checked, name)
    require_digest(name, draft_digest(files), digest)
    existing = await store.get_by_name(owner_id, manifest.name)
    changes: dict[str, bytes | None] = dict(files)
    if existing is not None:
        if existing.draft is not None and existing.source == "user":
            raise PluginValidationError(
                "name", f"{name!r} has an unpublished draft of your own; finish or discard it"
            )
        current = await store.files(owner_id, existing.id, "current")
        changes.update({path: None for path in current if path not in files})
    view = await store.write_draft(owner_id, manifest.name, changes, source="agent")
    published = await store.publish(owner_id, view.id)
    await discard_published(drafts.discard, name)
    return published


def plugin_library(root: Path, store: PluginStore) -> LibraryWriter:
    """Keeps ``root`` holding each published plugin as a folder of its files."""

    async def write(owner_id: str) -> None:
        published = await store.published(owner_id)
        bundles = {view.name: list(files.items()) for view, files in published}
        await asyncio.to_thread(sync_tree, root, bundles)

    return LibraryWriter("plugins", write)
