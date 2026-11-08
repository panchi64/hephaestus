"""The skills the agent can load, as one folder: ``~/skills`` in its computer.

Published stored skills first, then the platform's enabled ones, then those published
plugins contribute; a name is written once, from the source that wins it. The project's own
skills stay in the project, read from there (``agent/skills.py``).

The folder is rewritten when what is published changes, never on a turn's path: a turn
reads it as it stands.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from services.library import Bundles, sync_tree
from services.plugins import PluginStore
from services.skills.bundle import SKILL_FILE, render_skill_md
from services.skills.platform import PlatformSkills
from services.skills.store import SkillStore

logger = logging.getLogger(__name__)


async def published_skills(
    owner_id: str,
    store: SkillStore | None,
    platform: PlatformSkills | None,
    plugins: PluginStore | None,
) -> Bundles:
    """Every skill the agent may load, by folder name, each with its ``SKILL.md``."""
    bundles: dict[str, list[tuple[str, bytes]]] = {}
    if store is not None:
        for entry in await store.list_skills(owner_id, published_only=True):
            view = await store.get(owner_id, entry.id)
            files = await store.file_contents(owner_id, entry.id)
            bundles[view.name] = [(SKILL_FILE, render_skill_md(view.parsed()).encode()), *files]
    others = [
        *(await platform.enabled(owner_id) if platform is not None else ()),
        *(await plugins.skills(owner_id) if plugins is not None else ()),
    ]
    for found in others:
        if found.skill.name not in bundles:
            skill_md = render_skill_md(found.skill).encode()
            bundles[found.skill.name] = [(SKILL_FILE, skill_md), *found.files]
    return bundles


async def write_skills(
    root: Path,
    owner_id: str,
    store: SkillStore | None,
    platform: PlatformSkills | None,
    plugins: PluginStore | None,
) -> Path:
    """Bring ``root`` in line with what is published, and return it."""
    bundles = await published_skills(owner_id, store, platform, plugins)
    await asyncio.to_thread(sync_tree, root, bundles)
    return root


class SkillLibrary:
    """Keeps ``root`` in line with what is published, rewriting it after each change."""

    def __init__(
        self,
        root: Path,
        store: SkillStore,
        platform: PlatformSkills,
        plugins: PluginStore | None,
    ) -> None:
        self._root: Path = root
        self._store: SkillStore = store
        self._platform: PlatformSkills = platform
        self._plugins: PluginStore | None = plugins
        self._lock: asyncio.Lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()

    async def refresh(self, owner_id: str) -> Path:
        async with self._lock:
            return await write_skills(
                self._root, owner_id, self._store, self._platform, self._plugins
            )

    def changed(self, owner_id: str) -> None:
        """Rewrite the folder soon; for a store's change listener, which can't wait."""
        task = asyncio.get_running_loop().create_task(self._refresh_logged(owner_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def settle(self) -> None:
        """Wait for every rewrite in flight."""
        while self._tasks:
            _ = await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _refresh_logged(self, owner_id: str) -> None:
        try:
            _ = await self.refresh(owner_id)
        except Exception:
            logger.warning("could not write the published skills out", exc_info=True)
