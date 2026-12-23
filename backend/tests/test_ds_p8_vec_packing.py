"""Databases holding both vector formats, and the pass that packs the JSON ones."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray
from sqlalchemy import Engine
from sqlmodel import Session, select

from core.db import init_db, make_engine
from core.vault import Vault
from models.conversation import Conversation, Message
from models.corpus import CorpusChunk
from models.memory import Memory
from runs import RunRegistry
from services import vector_packing
from services.conversation_search import MessageCollection
from services.corpus.chunk_store import ChunkCollection
from services.embeddings import PACKED_PREFIX, decode_vector, encode_vector
from services.memory import MemoryCollection
from services.recall_index import Query, RecallIndex

OWNER = "operator"
MODEL = "fixture-model"
_VECTORS = {"a": [0.9, 0.1, 0.0], "b": [0.5, 0.5, 0.1], "c": [0.1, 0.2, 0.9]}
_TABLES = (Memory, CorpusChunk, Message)


async def _database(*, legacy: str = "abc") -> tuple[Engine, Vault]:
    """Rows ``a``–``c`` in each vector table, those named in ``legacy`` stored as JSON."""
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    with Session(engine) as session:
        session.add(Conversation(id="thread", owner_id=OWNER))
        session.commit()
        for seq, (key, vector) in enumerate(_VECTORS.items()):
            sealed = (
                vault.encrypt_str(json.dumps(vector))
                if key in legacy
                else encode_vector(vault, vector)
            )
            text = vault.encrypt_str(f"note {key}")
            session.add(
                Memory(
                    id=f"memory-{key}",
                    owner_id=OWNER,
                    content_enc=text,
                    embedding_enc=sealed,
                    embedding_model=MODEL,
                )
            )
            session.add(
                CorpusChunk(
                    id=f"chunk-{key}",
                    owner_id=OWNER,
                    source_kind="folder",
                    source_id="s",
                    external_ref=key,
                    content_hash=key,
                    text_enc=text,
                    embedding_enc=sealed,
                    embedding_model=MODEL,
                )
            )
            session.add(
                Message(
                    id=f"message-{key}",
                    conversation_id="thread",
                    seq=seq,
                    kind="request",
                    text=text,
                    blob=vault.encrypt_str("{}"),
                    embedding_enc=sealed,
                    embedding_model=MODEL,
                    attachment_ids=[],
                )
            )
        session.commit()
    return engine, vault


def _stored(engine: Engine) -> dict[str, str]:
    with Session(engine) as session:
        return {
            row.id: row.embedding_enc or ""
            for model_cls in _TABLES
            for row in session.exec(select(model_cls)).all()
        }


_memory_engine = make_engine


def _file_engine(path: Path) -> Engine:
    return _memory_engine(f"sqlite:///{path}")


async def _pack(engine: Engine, vault: Vault) -> int:
    return await vector_packing.pack_legacy_vectors(engine, vault, RunRegistry(), OWNER)


@pytest.mark.parametrize("legacy", ["", "b", "abc"])
async def test_a_database_with_both_formats_searches_every_store(legacy: str):
    engine, vault = await _database(legacy=legacy)
    index = RecallIndex(engine, vault)
    query = Query(set(), np.array([1.0, 0.0, 0.0]), MODEL)

    found = [
        [hit.doc.id for hit in await index.search(MemoryCollection(), OWNER, query, limit=3)],
        [hit.doc.id for hit in await index.search(ChunkCollection(), OWNER, query, limit=3)],
        [hit.doc.id for hit in await index.search(MessageCollection(), OWNER, query, limit=3)],
    ]

    assert found == [
        [f"{table}-{key}" for key in "abc"] for table in ("memory", "chunk", "message")
    ]


async def test_the_pass_packs_legacy_rows_without_changing_their_values():
    engine, vault = await _database(legacy="ab")
    before = _stored(engine)
    with Session(engine) as session:
        touched = {row.id: row.updated_at for row in session.exec(select(Memory)).all()}

    assert await _pack(engine, vault) == 6

    after = _stored(engine)
    for row_id, sealed in after.items():
        assert sealed.startswith(PACKED_PREFIX)
        assert "0.9" not in sealed and "0.5" not in sealed
        old, new = decode_vector(vault, before[row_id]), decode_vector(vault, sealed)
        assert old.tobytes() == new.tobytes()
    assert {k: v for k, v in after.items() if k.endswith("-c")} == {
        k: v for k, v in before.items() if k.endswith("-c")
    }
    with Session(engine) as session:
        assert {row.id: row.updated_at for row in session.exec(select(Memory)).all()} == touched


async def test_a_packed_database_is_neither_decrypted_nor_rewritten(
    monkeypatch: pytest.MonkeyPatch,
):
    engine, vault = await _database()
    _ = await _pack(engine, vault)
    packed = _stored(engine)

    def refuse(_vault: Vault, _sealed: str) -> None:
        raise AssertionError("decrypted a packed row")

    monkeypatch.setattr(vector_packing, "decode_vector", refuse)

    assert await _pack(engine, vault) == 0
    assert _stored(engine) == packed


async def test_a_vector_re_embedded_during_a_batch_keeps_its_new_value(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    # A file, so the re-embed below is a second connection's write.
    def on_a_file(_url: str) -> Engine:
        return _file_engine(tmp_path / "vectors.db")

    monkeypatch.setattr(sys.modules[__name__], "make_engine", on_a_file)
    engine, vault = await _database(legacy="abc")
    fresh = [0.25, 0.5, 0.75]
    real = encode_vector
    done: list[bool] = []

    def encode_after_a_re_embed(key: Vault, vector: Sequence[float] | NDArray[np.float32]) -> str:
        if not done:
            done.append(True)
            with Session(engine) as session:
                row = session.get(Memory, "memory-a")
                assert row is not None
                row.embedding_enc = real(key, fresh)
                session.add(row)
                session.commit()
        return real(key, vector)

    monkeypatch.setattr(vector_packing, "encode_vector", encode_after_a_re_embed)

    _ = await _pack(engine, vault)

    with Session(engine) as session:
        row = session.get(Memory, "memory-a")
        assert row is not None and row.embedding_enc is not None
        assert decode_vector(vault, row.embedding_enc).tolist() == fresh


async def test_the_pass_waits_while_a_run_is_live(monkeypatch: pytest.MonkeyPatch):
    engine, vault = await _database()
    before = _stored(engine)
    runs = RunRegistry()
    runs.claim("thread", OWNER)
    monkeypatch.setattr(vector_packing, "_BUSY_POLL_S", 0.01)
    task = asyncio.create_task(vector_packing.pack_legacy_vectors(engine, vault, runs, OWNER))
    await asyncio.sleep(0.05)

    assert not task.done() and _stored(engine) == before

    runs.release("thread", OWNER)
    assert await task == 9


async def test_the_pass_stops_when_the_vault_locks(monkeypatch: pytest.MonkeyPatch):
    engine, vault = await _database()
    monkeypatch.setattr(vector_packing, "_BATCH", 1)
    monkeypatch.setattr(vector_packing, "_PAUSE_S", 0.2)
    task = asyncio.create_task(_pack(engine, vault))
    while not any(v.startswith(PACKED_PREFIX) for v in _stored(engine).values()):
        await asyncio.sleep(0.005)

    vault.lock()

    assert await task == 1
    assert sum(v.startswith(PACKED_PREFIX) for v in _stored(engine).values()) == 1


async def test_an_unreadable_row_is_left_alone_and_its_value_stays_out_of_the_log(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    engine, vault = await _database()
    broken = vault.encrypt_str('["secret words"]')
    with Session(engine) as session:
        row = session.get_one(Memory, "memory-a")
        row.embedding_enc = broken
        session.commit()
    monkeypatch.setattr(vector_packing, "_BATCH", 1)

    with caplog.at_level(logging.WARNING):
        assert await _pack(engine, vault) == 8

    assert _stored(engine)["memory-a"] == broken
    assert "memory-a" in caplog.text and "secret words" not in caplog.text
