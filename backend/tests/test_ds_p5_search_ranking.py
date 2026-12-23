"""Recall ranking pinned over a fixed corpus, and id loads that go out in batches."""

from __future__ import annotations

import hashlib
import random
import tempfile
from collections.abc import Callable, Hashable
from pathlib import Path
from typing import override

import numpy as np
from sqlalchemy import event
from sqlmodel import Session

from core.db import init_db, make_engine
from core.vault import Vault
from models.memory import Memory
from services.memory import MemoryCollection
from services.recall_index import Collection, Doc, Loaded, Query, Ranked, RecallIndex

OWNER = "operator"
MODEL = "fixture-model"
_VECTORS = [
    [1.0, 0.0, 0.0],
    [1.0, 1.0, 0.0],
    [0.0, 1.0, 0.0],
    [1.0, 1.0, 1.0],
    [-1.0, 0.0, 0.0],
    [0.0, 0.0, 1.0],
    [2.0, 1.0, 0.0],
    [0.0, 0.0, 0.0],
]
#: Word by word, how often a text carries it: distinct enough that only equal texts tie.
_WORDS = {"alpha": 0.6, "beta": 0.3, "gamma": 0.1, "filler": 0.5, "other": 0.4}


class Corpus(Collection[int]):
    name: str = "fixture"

    def __init__(self) -> None:
        self.rows: dict[str, tuple[int, Loaded[int]]] = {}
        self.version: int = 0

    def put(self, number: int, rng: random.Random) -> None:
        doc_id = f"d{number:04d}"
        text = " ".join(word for word, rate in _WORDS.items() if rng.random() < rate)
        if text and rng.random() < 0.3:
            text = f"{text} {text}"
        vector = rng.choice(_VECTORS) if rng.random() < 0.85 else None
        model = None if vector is None else (MODEL if rng.random() < 0.9 else "other-model")
        self.version += 1
        self.rows[doc_id] = (
            self.version,
            Loaded(Doc(doc_id, None, number % 7), text, vector, model),
        )

    @override
    def signature(self, session: Session, owner_id: str) -> Hashable:
        return (self.version, len(self.rows))

    @override
    def stamps(self, session: Session, owner_id: str) -> dict[str, Hashable]:
        ids = list(self.rows)
        random.Random(3).shuffle(ids)
        return {doc_id: self.rows[doc_id][0] for doc_id in ids}

    @override
    def load(
        self, session: Session, vault: Vault, owner_id: str, ids: list[str]
    ) -> list[Loaded[int]]:
        return [self.rows[doc_id][1] for doc_id in sorted(ids)]


_X = np.array([1.0, 0.0, 0.0])
_QUERIES: dict[str, Query] = {
    "dense-x": Query(set(), _X, MODEL),
    "dense-diagonal": Query(set(), np.array([1.0, 1.0, 0.5]), MODEL),
    "lexical-one": Query({"alpha"}, None, None),
    "lexical-many": Query({"alpha", "beta", "gamma"}, None, None),
    "fused-one": Query({"beta"}, _X, MODEL),
    "fused-many": Query({"alpha", "gamma"}, np.array([0.0, 1.0, 1.0]), MODEL),
    "no-match": Query({"absent"}, _X, "unknown-model"),
}
_FILTERS: dict[str, Callable[[Doc[int]], bool] | None] = {
    "all": None,
    "some": lambda doc: doc.meta != 0,
    "few": lambda doc: doc.meta == 3,
}
_LIMITS = (0, 1, 2, 5, 40, 2000)


def _line(hit: Ranked[int]) -> str:
    dense = "-" if hit.dense is None else f"{hit.dense:.6f}"
    sparse = "-" if hit.sparse is None else f"{hit.sparse:.9f}"
    return f"{hit.doc.id} {hit.matched_by} {hit.score:.12f} {dense} {sparse}"


async def _rankings(index: RecallIndex, corpus: Corpus) -> tuple[str, dict[str, list[str]]]:
    digest = hashlib.sha256()
    heads: dict[str, list[str]] = {}
    for name, query in _QUERIES.items():
        for filtered, keep in _FILTERS.items():
            for limit in _LIMITS:
                hits = await index.search(corpus, OWNER, query, limit=limit, keep=keep)
                digest.update(f"{name}/{filtered}/{limit}\n".encode())
                digest.update("\n".join(map(_line, hits)).encode())
                if filtered == "all" and limit == 5:
                    heads[name] = [hit.doc.id for hit in hits]
    return digest.hexdigest(), heads


async def _index() -> RecallIndex:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    return RecallIndex(engine, vault)


async def test_rankings_are_unchanged_across_inserts_removals_and_edits():
    index, corpus, rng = await _index(), Corpus(), random.Random(11)
    for number in range(600):
        corpus.put(number, rng)
    built = await _rankings(index, corpus)

    for number in range(0, 600, 4):
        del corpus.rows[f"d{number:04d}"]
        _ = await index.docs(corpus, OWNER)
    removed = await _rankings(index, corpus)

    for number in [*range(1, 600, 9), *range(600, 700)]:
        corpus.put(number, rng)
        _ = await index.docs(corpus, OWNER)
    edited = await _rankings(index, corpus)

    assert [built, removed, edited] == _EXPECTED


async def test_a_large_load_goes_out_in_batches_and_returns_every_row():
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    ids = [f"m{number:04d}" for number in range(1201)]
    with Session(engine) as session:
        for memory_id in ids:
            session.add(Memory(id=memory_id, owner_id=OWNER, content_enc=vault.encrypt_str("note")))
        session.commit()
    bound: list[int] = []

    def record(
        _connection: object,
        _cursor: object,
        statement: str,
        parameters: tuple[str, ...],
        *_rest: object,
    ) -> None:
        if "memories.id IN" in statement:
            bound.append(len(parameters))

    event.listen(engine, "before_cursor_execute", record)
    docs = await RecallIndex(engine, vault).docs(MemoryCollection(), OWNER)

    assert [doc.id for doc in docs] == ids
    assert bound == [500, 500, 201]


_EXPECTED: list[tuple[str, dict[str, list[str]]]] = [
    (
        "58e98829b9d0e81d7b852ffe1b4ebb0a8d844bdcf54d52ccee9e4e65aaabadca",
        {
            "dense-x": ["d0013", "d0017", "d0035", "d0039", "d0042"],
            "dense-diagonal": ["d0002", "d0005", "d0012", "d0024", "d0028"],
            "lexical-one": ["d0104", "d0109", "d0122", "d0146", "d0168"],
            "lexical-many": ["d0065", "d0358", "d0522", "d0528", "d0367"],
            "fused-one": ["d0063", "d0178", "d0097", "d0129", "d0072"],
            "fused-many": ["d0028", "d0081", "d0179", "d0576", "d0308"],
            "no-match": [],
        },
    ),
    (
        "1854d1ca910e4f3aa0e969096b0fb9b7ed08650f3ab7b416346e179170d92e00",
        {
            "dense-x": ["d0013", "d0017", "d0035", "d0039", "d0042"],
            "dense-diagonal": ["d0002", "d0005", "d0031", "d0046", "d0069"],
            "lexical-one": ["d0109", "d0122", "d0146", "d0261", "d0330"],
            "lexical-many": ["d0065", "d0358", "d0522", "d0367", "d0474"],
            "fused-one": ["d0063", "d0178", "d0097", "d0129", "d0138"],
            "fused-many": ["d0081", "d0179", "d0313", "d0187", "d0037"],
            "no-match": [],
        },
    ),
    (
        "b0caf2f7542439de879d74202b022dc7fe844b29c4ee6e21ff74d1efbb2c1dc2",
        {
            "dense-x": ["d0013", "d0017", "d0035", "d0039", "d0042"],
            "dense-diagonal": ["d0002", "d0005", "d0028", "d0031", "d0069"],
            "lexical-one": ["d0122", "d0146", "d0261", "d0330", "d0346"],
            "lexical-many": ["d0065", "d0064", "d0358", "d0522", "d0367"],
            "fused-one": ["d0063", "d0178", "d0097", "d0129", "d0138"],
            "fused-many": ["d0081", "d0179", "d0608", "d0313", "d0028"],
            "no-match": [],
        },
    ),
]
