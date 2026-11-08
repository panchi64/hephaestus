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
            folders.drafts / "plugins", max_bytes=BUNDLE_MAX_BYTES
        )

    def list(self) -> list[PluginDraft]:
        drafts: list[PluginDraft] = []
        for name in self._folders.names():
            try:
                manifest = validate_files(self.read(name))
            except (NotFoundError, PluginValidationError) as exc:
                drafts.append(PluginDraft(name, None, str(exc)))
                continue
            drafts.append(PluginDraft(name, manifest.description, None))
        return drafts

    def read(self, name: str) -> Bundle:
        return self._folders.read(name)

    def find(self, name: str) -> tuple[PluginManifest, Bundle] | None:
        """The draft ``name`` with its manifest, or None when there is no such draft.

        Raises:
            PluginValidationError: the draft is there but is no valid plugin.
        """
        try:
            files = self.read(name)
        except NotFoundError:
            return None
        return validate_files(files), files

    def discard(self, name: str) -> None:
        self._folders.discard(name)


async def publish_plugin_draft(
    store: PluginStore, drafts: PluginDrafts, owner_id: str, name: str
) -> PluginView:
    """Publish the draft ``name`` as that plugin's version, and remove the draft.

    Raises:
        PluginValidationError: the draft is no valid plugin.
    """
    files = await asyncio.to_thread(drafts.read, name)
    manifest = validate_files(files)
    existing = await store.get_by_name(owner_id, manifest.name)
    changes: dict[str, bytes | None] = dict(files)
    if existing is not None:
        current = await store.files(owner_id, existing.id, "current")
        changes.update({path: None for path in current if path not in files})
    view = await store.write_draft(owner_id, manifest.name, changes, source="agent")
    published = await store.publish(owner_id, view.id)
    await asyncio.to_thread(drafts.discard, name)
    return published


def plugin_library(root: Path, store: PluginStore) -> LibraryWriter:
    """Keeps ``root`` holding each published plugin as a folder of its files."""

    async def write(owner_id: str) -> None:
        published = await store.published(owner_id)
        bundles = {view.name: list(files.items()) for view, files in published}
        await asyncio.to_thread(sync_tree, root, bundles)

    return LibraryWriter("plugins", write)
