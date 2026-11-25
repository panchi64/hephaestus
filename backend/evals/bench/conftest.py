"""Bench gating and live fixtures.

Every test here is skipped unless all six ``HEPH_EVAL_*`` names are set (or the names a
module lists in its own ``REQUIRED_ENV``), in the environment or in ``evals/.env``.

The preflight makes one real embed call before any measurement. A wrong or missing
embedding endpoint degrades recall to keyword-only silently, and without the preflight
that run would be read as the embeddings' true quality.
"""

from __future__ import annotations

import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from core.db import init_db, make_engine
from core.vault import Vault
from evals.bench.live import EnvEmbedder, build_chat_model, missing_env
from evals.drive.keys import provider_key
from services.conversation_search import ConversationSearch
from services.conversations import ConversationStore
from services.memory import MemoryStore
from services.memory_files import MemoryFolder
from services.shapes import as_list

OWNER = "operator"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "live_models: requires the six HEPH_EVAL_* env vars (a live embedding + chat "
        + "endpoint); auto-skipped otherwise.",
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test in this dir ``live_models`` and skip each one whose env is
    absent — so the suite is invisible to a credential-free ``uv run pytest``. A module
    that declares ``REQUIRED_ENV`` is gated on those names instead of the six."""
    for item in items:
        item.add_marker(pytest.mark.live_models)
        absent = _absent_for(item)
        if absent:
            item.add_marker(pytest.mark.skip(reason=f"live evals: set {', '.join(absent)}"))


def _absent_for(item: pytest.Item) -> list[str]:
    own: object = (
        getattr(item.module, "REQUIRED_ENV", None) if isinstance(item, pytest.Function) else None
    )
    names = as_list(own)
    if names is None:
        return missing_env()
    return [name for name in names if isinstance(name, str) and not provider_key(name)]


@pytest.fixture
def embedder() -> EnvEmbedder:
    """The live env-backed embedder under test."""
    return EnvEmbedder.from_env()


@pytest.fixture
def chat_model():
    """A single Pydantic AI chat model built from the env endpoint."""
    return build_chat_model()


@pytest.fixture(autouse=True)
async def _preflight(embedder: EnvEmbedder) -> None:
    """One live embed call before any measurement — fail loudly if the endpoint is
    not actually returning vectors, so a degraded keyword-only run can't masquerade
    as real embedding quality."""
    batch = await embedder.embed(OWNER, ["probe"])
    assert batch.vectors, "preflight: embedding endpoint returned no vectors"
    assert batch.dim > 0, "preflight: embedding endpoint returned a zero-dim vector"
    assert len(batch.vectors[0]) == batch.dim, "preflight: vector length disagrees with dim"


async def _unlocked_vault() -> Vault:
    """A fresh keyfile-backed vault, unlocked — kept off the real ``data/`` dir."""
    vault = Vault(Path(tempfile.mkdtemp()) / "keyfile.json")
    await vault.setup("pw")
    return vault


@pytest.fixture
async def memory_store(embedder: EnvEmbedder) -> MemoryStore:
    """A live-embedder ``MemoryStore`` on a throwaway in-memory DB."""
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = await _unlocked_vault()
    return MemoryStore(engine, vault, embedder, MemoryFolder(Path(tempfile.mkdtemp())))


@pytest.fixture
async def conversation_search(
    embedder: EnvEmbedder,
) -> AsyncIterator[tuple[ConversationStore, ConversationSearch]]:
    """A live-embedder conversation store + its cross-chat search, on a throwaway DB.

    The drainer is started so seeded turns embed through the real persistence path;
    it is stopped on teardown."""
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = await _unlocked_vault()
    store = ConversationStore(engine, vault, embedder)
    await store.start()
    search = ConversationSearch(engine, vault, embedder, store)
    try:
        yield store, search
    finally:
        await store.stop()
