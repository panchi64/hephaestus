"""Concurrent calls on one key take turns, calls on different keys do not: checkpoint
stores, the home's files and conversation trees."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import override

import pytest
from pydantic_ai import ModelRequest, UserPromptPart
from sqlalchemy import Engine, event

from core.db import init_db, make_engine
from core.vault import Vault
from services.conversations import ConversationStore
from services.home.backend import HomeBackend, Mount
from services.home.checkpoints import Checkpoints, Turn
from services.home.paths import SESSION
from services.home.within import write_file
from tests.test_ds_gap_lock_serialisation import (
    ARRIVAL_S,
    OVERLAP_WINDOW_S,
    Gate,
    ThreadGate,
)

# --- checkpoints ----------------------------------------------------------------------


class _SlowCommits(Checkpoints):
    def __init__(self, store_dir: Path, gate: Gate) -> None:
        super().__init__(store_dir)
        self._gate: Gate = gate

    @override
    async def _git(
        self, store: Path, root: Path | None, *args: str, stdin: bytes | None = None
    ) -> bytes:
        if args[0] == "commit-tree":
            await self._gate.hold()
        return await super()._git(store, root, *args, stdin=stdin)


async def test_two_runs_of_a_turn_take_one_before_snapshot(tmp_path: Path):
    roots = [tmp_path / "app", tmp_path / "web"]
    for root in roots:
        root.mkdir()
        _ = (root / "main.py").write_text("one\n")
    gate = Gate()
    store = _SlowCommits(tmp_path / "checkpoints", gate)
    turn = Turn("conv-1", "prompt-1")

    tasks = [asyncio.create_task(store.begin("run-1", turn, "proj-1", roots[0]))]
    try:
        assert await gate.arrived()
        tasks.append(asyncio.create_task(store.begin("run-2", turn, "proj-1", roots[0])))
        assert not await gate.arrived(OVERLAP_WINDOW_S)
        tasks.append(asyncio.create_task(store.begin("run-3", turn, "proj-2", roots[1])))
        assert await gate.arrived()
    finally:
        gate.release.set()
    _ = await asyncio.gather(*tasks)
    assert not await gate.arrived(0)


# --- the home's files -----------------------------------------------------------------


async def test_a_read_never_sees_a_file_half_rewritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _ = (tmp_path / "notes.md").write_bytes(b"old contents")
    _ = (tmp_path / "other.md").write_bytes(b"other")
    backend = HomeBackend([Mount(SESSION, tmp_path, writable=True)], key="t")
    gate = ThreadGate()

    def write_in_two_steps(root: Path, rel: str, data: bytes) -> None:
        write_file(root, rel, data[:3])
        gate.hold()
        write_file(root, rel, data)

    monkeypatch.setattr("services.home.backend.write_file", write_in_two_steps)
    notes = f"{SESSION.path}/notes.md"

    write = asyncio.create_task(backend.write_bytes(notes, b"new contents"))
    read: asyncio.Task[bytes] | None = None
    try:
        assert await gate.arrived()
        read = asyncio.create_task(backend.read_bytes(notes))
        done, _ = await asyncio.wait({read}, timeout=OVERLAP_WINDOW_S)
        assert not done
        async with asyncio.timeout(ARRIVAL_S):
            assert await backend.read_bytes(f"{SESSION.path}/other.md") == b"other"
    finally:
        gate.release.set()
    await write
    assert await read == b"new contents"


# --- conversation trees ---------------------------------------------------------------


async def _stored_threads(tmp_path: Path) -> tuple[Engine, Vault, list[str]]:
    """Two threads with a turn each, on a file database so a read and a delete can overlap."""
    engine = make_engine(f"sqlite:///{tmp_path / 'app.db'}")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    writer = ConversationStore(engine, vault)
    await writer.start()
    try:
        ids = [await writer.create_conversation("operator") for _ in range(2)]
        for conversation_id in ids:
            turn = ModelRequest(parts=[UserPromptPart(content="q")])
            _ = writer.record(conversation_id, [turn])
        await writer.flush()
    finally:
        await writer.stop()
    return engine, vault, ids


def _gate_loads(engine: Engine) -> ThreadGate:
    """Hold every rehydrate once its query for the thread's messages has run."""
    gate = ThreadGate()

    def hold(_conn: object, _cursor: object, statement: str, *_rest: object) -> None:
        if statement.startswith("SELECT") and "FROM message" in statement:
            gate.hold()

    event.listen(engine, "after_cursor_execute", hold)
    return gate


async def test_two_reads_of_a_cold_thread_rehydrate_it_once(tmp_path: Path):
    engine, vault, (one, two) = await _stored_threads(tmp_path)
    store = ConversationStore(engine, vault)
    gate = _gate_loads(engine)

    tasks = [asyncio.create_task(store.tree(one))]
    try:
        assert await gate.arrived()
        tasks.append(asyncio.create_task(store.tree(one)))
        assert not await gate.arrived(OVERLAP_WINDOW_S)
        tasks.append(asyncio.create_task(store.tree(two)))
        assert await gate.arrived()
    finally:
        gate.release.set()
    first, again, _ = await asyncio.gather(*tasks)
    assert first is again
    assert not await gate.arrived(0)


async def test_a_thread_deleted_during_a_rehydrate_does_not_stay_cached(tmp_path: Path):
    engine, vault, (one, _) = await _stored_threads(tmp_path)
    store = ConversationStore(engine, vault)
    gate = _gate_loads(engine)

    read = asyncio.create_task(store.tree(one))
    delete: asyncio.Task[None] | None = None
    try:
        assert await gate.arrived()
        delete = asyncio.create_task(store.delete_conversation(one))
        _ = await asyncio.wait({delete}, timeout=OVERLAP_WINDOW_S)
    finally:
        gate.release.set()
    _ = await read
    await delete
    assert store.cache_get(one) is None
