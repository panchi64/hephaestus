"""The Private area's container: private session folders live in it, it is mounted only
while the area is open, and only a private chat's home sees it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pydantic_ai.workspaces.protocol import WorkspaceReadOnlyError

from core.container import ServiceContainer
from core.exceptions import PrivateAreaLocked
from runs import Run, RunStream
from services.home.backend import HomeBackend, Mount
from services.home.paths import SESSION, SESSIONS
from services.home.scratch import ScratchDirs
from services.private_area import PrivateArea
from services.private_container import PrivateContainer
from services.sandbox.base import safe_key
from services.settings_store import SettingsStore
from tools.deps import RunDeps
from tools.home import resolve_run_home

from ._volume import DirectoryVolume
from .test_platform_search import OWNER, Platform, make_platform

PIN = "4821"


@dataclass
class Env:
    platform: Platform
    scratch: ScratchDirs
    volume: DirectoryVolume
    area: PrivateArea
    released: list[str] = field(default_factory=list)

    async def sessions_root(self, conversation_id: str) -> Path | None:
        run = Run(id="r1", kind="chat", owner_id=OWNER, stream=RunStream())
        caps = ServiceContainer.of(self.area, self.scratch)
        deps = RunDeps(run=run, owner_id=OWNER, conversation_id=conversation_id, caps=caps)
        home = await resolve_run_home(deps)
        mount = home.mount(SESSIONS) if home is not None else None
        return mount.root if mount is not None else None


@pytest.fixture
async def env(tmp_path: Path) -> AsyncIterator[Env]:
    platform = await make_platform()
    scratch = ScratchDirs(tmp_path / "work", private_root=tmp_path / "private" / "sessions")
    platform.store.on_privacy(scratch.file)
    volume = DirectoryVolume(tmp_path / "private")
    released: list[str] = []

    async def release(key: str) -> None:
        released.append(key)

    container = PrivateContainer(volume, lambda: b"k" * 32, scratch, release=release)
    area = PrivateArea(
        platform.vault, SettingsStore(platform.engine), platform.store, container=container
    )
    yield Env(platform, scratch, volume, area, released)
    await platform.store.stop()


async def test_the_container_is_mounted_only_while_the_area_is_open(env: Env):
    await env.area.set_pin(OWNER, PIN)
    assert env.volume.is_mounted()
    await env.area.relock()
    assert not env.volume.is_mounted()
    assert await env.area.unlock(OWNER, PIN)
    assert env.volume.is_mounted()


async def test_an_expired_area_is_unmounted_by_the_sweep(env: Env):
    await env.area.set_pin(OWNER, PIN)
    env.area.lock()
    assert env.volume.is_mounted()
    await env.area.sweep()
    assert not env.volume.is_mounted()


async def test_filing_a_chat_moves_its_folder_and_ends_its_machine(env: Env):
    await env.area.set_pin(OWNER, PIN)
    chat = await env.platform.store.create_conversation(OWNER)
    _ = env.scratch.acquire(chat).ensure_workspace()
    _ = (env.scratch.path(chat) / "notes.md").write_text("mine")

    _ = await env.area.set_private(OWNER, chat, True)

    sealed = env.scratch.path(chat)
    assert sealed.is_relative_to(env.volume.mountpoint)
    assert (sealed / "notes.md").read_text() == "mine"
    assert not (env.scratch.root / safe_key(chat)).exists()
    assert env.released == [chat]

    _ = await env.area.set_private(OWNER, chat, False)
    assert env.scratch.path(chat).parent == env.scratch.root
    assert (env.scratch.path(chat) / "notes.md").read_text() == "mine"


async def test_a_private_chats_folder_is_refused_while_the_area_is_locked(env: Env):
    await env.area.set_pin(OWNER, PIN)
    parent = await env.platform.store.create_conversation(OWNER)
    _ = await env.area.set_private(OWNER, parent, True)
    child = await env.platform.store.create_conversation(OWNER, parent_id=parent)
    _ = env.scratch.path(child)

    await env.area.relock()

    assert set(env.released) >= {parent, child}
    for chat in (parent, child):
        with pytest.raises(PrivateAreaLocked):
            _ = env.scratch.path(chat)


async def test_a_folder_left_outside_moves_in_when_the_area_opens(env: Env):
    await env.area.set_pin(OWNER, PIN)
    chat = await env.platform.store.create_conversation(OWNER)
    _ = await env.area.set_private(OWNER, chat, True)
    await env.area.relock()
    stray = env.scratch.root / safe_key(chat)
    stray.mkdir(parents=True)
    _ = (stray / "old.md").write_text("from before")

    assert await env.area.unlock(OWNER, PIN)

    assert not stray.exists()
    assert (env.scratch.path(chat) / "old.md").read_text() == "from before"


async def test_strays_move_in_at_startup_without_opening_the_area(env: Env):
    chat = await env.platform.store.create_conversation(OWNER, private=True)
    stray = env.scratch.root / safe_key(chat)
    stray.mkdir(parents=True)
    container = PrivateContainer(env.volume, lambda: b"k" * 32, env.scratch)

    await container.take_in_strays()

    assert not stray.exists()
    assert not env.volume.is_mounted()
    assert not env.area.is_unlocked()
    assert (env.volume.mountpoint / "sessions" / safe_key(chat)).is_dir()


async def test_no_chat_mounts_the_private_sessions(env: Env):
    # A private chat reads another one only through `platform_read`, which asks each time.
    await env.area.set_pin(OWNER, PIN)
    ordinary = await env.platform.store.create_conversation(OWNER)
    private = await env.platform.store.create_conversation(OWNER)
    _ = await env.area.set_private(OWNER, private, True)

    assert await env.sessions_root(ordinary) == env.scratch.root
    assert await env.sessions_root(private) == env.scratch.root


async def test_the_session_history_is_not_the_agents_to_write(tmp_path: Path):
    backend = HomeBackend([Mount(SESSION, tmp_path, writable=True)], key="t")
    with pytest.raises(WorkspaceReadOnlyError):
        await backend.write_bytes("~/session/.history/transcript.md", b"x")
    await backend.write_bytes("~/session/history.md", b"x")
