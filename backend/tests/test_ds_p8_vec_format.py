"""The packed vector format, its JSON predecessor, and ranking parity between them."""

from __future__ import annotations

import base64
import json
import random
import tempfile
from collections.abc import Hashable
from pathlib import Path
from typing import override

import numpy as np
import pytest
from sqlmodel import Session

from core.db import init_db, make_engine
from core.vault import Vault
from services.embeddings import PACKED_PREFIX, decode_vector, encode_vector
from services.recall_index import Collection, Doc, Loaded, Query, RecallIndex

OWNER = "operator"
MODEL = "fixture-model"
DIM = 1536


async def _vault() -> Vault:
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    return vault


def _vector(rng: random.Random, dim: int = DIM) -> list[float]:
    return [rng.gauss(0, 0.03) for _ in range(dim)]


def _legacy(vault: Vault, vector: list[float]) -> str:
    return vault.encrypt_str(json.dumps(vector))


async def test_a_packed_vector_round_trips_to_float32():
    vault, vector = await _vault(), _vector(random.Random(1))
    sealed = encode_vector(vault, vector)

    decoded = decode_vector(vault, sealed)

    assert sealed.startswith(PACKED_PREFIX)
    assert decoded.dtype == np.float32
    assert decoded.tobytes() == np.asarray(vector, dtype="<f4").tobytes()


async def test_a_json_vector_decodes_to_the_same_array_as_its_packed_form():
    vault, vector = await _vault(), _vector(random.Random(2))

    old = decode_vector(vault, _legacy(vault, vector))

    assert old.dtype == np.float32
    assert old.tobytes() == decode_vector(vault, encode_vector(vault, vector)).tobytes()


async def test_the_marker_cannot_begin_a_sealed_json_value():
    vault = await _vault()
    alphabet = base64.b64encode(bytes(range(256))).decode()

    assert ":" in PACKED_PREFIX and ":" not in alphabet
    assert all(":" not in _legacy(vault, [float(n)]) for n in range(200))


async def test_garbage_and_truncated_values_are_rejected():
    vault = await _vault()
    truncated = PACKED_PREFIX + base64.b64encode(vault.encrypt_bytes(b"\x00" * 7)).decode()

    for bad in (truncated, PACKED_PREFIX + "not base64!", vault.encrypt_str("nonsense")):
        with pytest.raises(ValueError):
            _ = decode_vector(vault, bad)


async def test_the_packed_value_is_under_a_quarter_of_the_json_one():
    vault, vector = await _vault(), _vector(random.Random(3))

    packed, legacy = encode_vector(vault, vector), _legacy(vault, vector)

    assert len(legacy) / len(packed) > 4


class _Sealed(Collection[None]):
    """Rows whose vectors come out of the vault in one stored form."""

    name: str = "sealed"

    def __init__(self, vault: Vault, rows: dict[str, tuple[str, str]]) -> None:
        self._vault: Vault = vault
        self._rows: dict[str, tuple[str, str]] = rows

    @override
    def signature(self, session: Session, owner_id: str) -> Hashable:
        return len(self._rows)

    @override
    def stamps(self, session: Session, owner_id: str) -> dict[str, Hashable]:
        return {doc_id: 1 for doc_id in self._rows}

    @override
    def load(
        self, session: Session, vault: Vault, owner_id: str, ids: list[str]
    ) -> list[Loaded[None]]:
        return [
            Loaded(
                Doc(doc_id, None, None),
                self._rows[doc_id][0],
                decode_vector(self._vault, self._rows[doc_id][1]),
                MODEL,
            )
            for doc_id in ids
        ]


async def test_legacy_and_packed_vectors_rank_identically_dense_and_fused():
    vault, rng = await _vault(), random.Random(4)
    words = ("alpha", "beta", "gamma", "delta")
    base = [_vector(rng, 64) for _ in range(12)]
    corpus: dict[str, tuple[str, list[float]]] = {}
    for number in range(400):
        # Repeats and near-repeats, so ties and last-bit differences decide positions.
        vector = list(rng.choice(base))
        if number % 3:
            vector[rng.randrange(64)] += rng.choice((1e-9, 1e-4, 0.02))
        corpus[f"d{number:04d}"] = (" ".join(rng.sample(words, rng.randrange(4))), vector)

    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    forms = {
        "legacy": {k: (text, _legacy(vault, v)) for k, (text, v) in corpus.items()},
        "packed": {k: (text, encode_vector(vault, v)) for k, (text, v) in corpus.items()},
    }
    forms["mixed"] = {k: forms["legacy" if int(k[1:]) % 2 else "packed"][k] for k in corpus}
    queries = [
        Query(tokens, np.asarray(_vector(rng, 64)), MODEL)
        for tokens in (set[str](), {"alpha"}, {"beta", "gamma"})
        for _ in range(5)
    ]

    results: dict[str, list[list[tuple[str, float, float | None]]]] = {}
    for name, rows in forms.items():
        index = RecallIndex(engine, vault)
        results[name] = [
            [
                (hit.doc.id, hit.score, hit.dense)
                for hit in await index.search(_Sealed(vault, rows), OWNER, query, limit=50)
            ]
            for query in queries
        ]

    assert all(results["legacy"])
    assert results["legacy"] == results["packed"] == results["mixed"]
