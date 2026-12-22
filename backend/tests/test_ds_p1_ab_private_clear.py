"""A private thread's session folder never reaches the ordinary sessions root by its deletion."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx2
from fastapi import FastAPI

from routes.deps import OPERATOR_ID, AppState, app_state
from services.home.scratch import ScratchDirs
from services.home.within import PARKED_PREFIX

from ._helpers import client_app
from ._json import arr, json_body, n
from .test_backup_routes import send_backup
from .test_backup_threads import SECRET as BACKUP_SECRET
from .test_backup_threads import turn

PASSWORD = {"password": "correct horse"}
PIN = {"pin": "4821"}
SECRET = "zebrafinch settlement"
NOTE = "notes.md"


@dataclass
class Install:
    client: httpx2.AsyncClient
    app: FastAPI

    @property
    def state(self) -> AppState:
        return app_state(self.app)

    @property
    def ordinary_root(self) -> Path:
        return self.state.scratch.root

    @property
    def private_root(self) -> Path:
        return self.state.settings.private_sessions_dir

    async def post(self, path: str, body: dict[str, str] | None = None) -> httpx2.Response:
        response = await self.client.post(path, json=body)
        assert response.status_code == 200, (path, response.text)
        return response

    async def thread(self, *, private: bool, parent_id: str | None = None) -> str:
        """A thread with ``SECRET`` in its session folder."""
        thread = await self.state.conversations.create_conversation(
            OPERATOR_ID, private=private, parent_id=parent_id
        )
        self.state.scratch.acquire(thread).write_file(NOTE, SECRET.encode())
        return thread

    async def reopen(self) -> None:
        """Lock the vault, log in again and open the Private area."""
        _ = await self.post("/auth/lock")
        _ = await self.post("/auth/login", PASSWORD)
        _ = await self.post("/private/unlock", PIN)


def _notes(root: Path) -> list[Path]:
    return sorted(root.rglob(NOTE))


@asynccontextmanager
async def _install(home: Path) -> AsyncGenerator[Install]:
    async with client_app(auth_enabled=True, passphrase=None, home=home) as (client, app):
        env = Install(client, app)
        _ = await env.post("/setup", PASSWORD)
        _ = await env.post("/private/pin", PIN)
        yield env


async def test_clearing_chats_while_the_area_is_locked_keeps_private_threads(tmp_path: Path):
    async with _install(tmp_path) as env:
        hidden = await env.thread(private=True)
        child = await env.thread(private=True, parent_id=hidden)
        plain = await env.thread(private=False)
        _ = await env.post("/private/lock")

        result = json_body(await env.post("/data/clear/chats"))

        assert n(result["deleted"]) == 1
        assert arr(result["skipped_ids"]) == []
        await env.reopen()
        assert _notes(env.ordinary_root) == []
        store = env.state.conversations
        kept = [await store.exists(t, OPERATOR_ID) for t in (hidden, child, plain)]
        assert kept == [True, True, False]
        assert len(_notes(env.private_root)) == 2


async def test_clearing_chats_while_the_area_is_open_takes_private_threads(tmp_path: Path):
    async with _install(tmp_path) as env:
        hidden = await env.thread(private=True)

        result = json_body(await env.post("/data/clear/chats"))

        assert (n(result["deleted"]), arr(result["skipped_ids"])) == (1, [])
        assert not await env.state.conversations.exists(hidden, OPERATOR_ID)
        assert _notes(env.private_root) == []


async def _delete_as_the_area_closes(env: Install) -> None:
    """Delete a private thread whose folder is unmounted before it can be removed."""
    hidden = await env.thread(private=True)

    async def close(_owner: str, _threads: Collection[str], _private: frozenset[str]) -> None:
        await env.state.private_area.relock()

    env.state.conversation_teardown.on_deleted(close)
    assert (await env.client.delete(f"/conversations/{hidden}")).status_code == 204
    assert len(_notes(env.private_root)) == 1


async def test_a_folder_the_delete_could_not_reach_goes_when_the_area_opens(tmp_path: Path):
    async with _install(tmp_path) as env:
        await _delete_as_the_area_closes(env)

        _ = await env.post("/private/unlock", PIN)

        assert _notes(env.ordinary_root) + _notes(env.private_root) == []


async def test_a_folder_the_delete_could_not_reach_goes_after_a_new_login(tmp_path: Path):
    async with _install(tmp_path) as env:
        await _delete_as_the_area_closes(env)

        await env.reopen()

        assert _notes(env.ordinary_root) + _notes(env.private_root) == []


async def test_a_thread_filed_out_whose_folder_stayed_behind_gets_it_back(tmp_path: Path):
    async with _install(tmp_path) as env:
        thread = await env.thread(private=True)
        _ = await env.post("/private/lock")
        # The row changed and the process ended before the folder was moved.
        _ = await env.state.conversations.set_private(thread, False)

        await env.reopen()

        note = env.state.scratch.path(thread) / NOTE
        assert note.read_text() == SECRET
        assert _notes(env.ordinary_root) == [note]
        assert _notes(env.private_root) == []


def test_a_folder_a_crash_left_mid_move_stays_where_it_is(tmp_path: Path):
    ordinary, sealed = tmp_path / "sessions", tmp_path / "private"
    parked = sealed / f"{PARKED_PREFIX}0123abcd"
    parked.mkdir(parents=True)
    _ = (parked / NOTE).write_text(SECRET)
    scratch = ScratchDirs(ordinary, private_root=sealed)
    scratch.opened_private(True)

    scratch.settle()

    assert (parked / NOTE).read_text() == SECRET
    assert _notes(ordinary) == []


async def test_a_deleted_private_thread_a_backup_brings_back_ordinary_keeps_its_folder(
    tmp_path: Path,
):
    async with _install(tmp_path) as env:
        conversations = env.state.conversations
        thread = await conversations.create_conversation(OPERATOR_ID)
        _ = conversations.record(thread, turn("q", "a"))
        await conversations.flush()
        saved = (await env.post("/backup/export", {"secret": BACKUP_SECRET})).content
        _ = await conversations.set_private(thread, True)
        assert (await env.client.delete(f"/conversations/{thread}")).status_code == 204

        assert (await send_backup(env.client, saved, BACKUP_SECRET)).status_code == 200
        env.state.scratch.acquire(thread).write_file(NOTE, SECRET.encode())
        _ = await env.post("/private/lock")
        _ = await env.post("/private/unlock", PIN)

        assert not env.state.scratch.is_private(thread)
        assert _notes(env.ordinary_root) == [env.state.scratch.path(thread) / NOTE]
        assert _notes(env.private_root) == []
