"""The embedding capability — turn text into vectors for semantic recall.

A thin async interface over the configured ``embedding``-role endpoint (resolved
from the model registry). It calls the provider's OpenAI-compatible
``/embeddings`` API directly, since embeddings are not a Pydantic AI chat model.

Pluggable by design (the :class:`Embedder` protocol): the real implementation
talks to a model server; tests inject a deterministic fake. **Graceful
degradation (`XC-DEG-1`):** when no embedding endpoint is configured the embedder
is *unavailable* and raises :class:`~core.exceptions.DegradedCapabilityError`,
which the memory store catches to fall back to keyword recall (`MEM-2`).
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np
from numpy.typing import NDArray
from openai import APIConnectionError, AsyncOpenAI
from pydantic import TypeAdapter
from sqlalchemy import ColumnElement, Engine, or_
from sqlmodel import Session, col

from core.db import in_session
from core.exceptions import DegradedCapabilityError
from core.vault import Vault
from runs import EndpointGate
from services.endpoint_spec import EndpointSpec

logger = logging.getLogger(__name__)

_VECTOR = TypeAdapter(list[float])
#: Marks a sealed value holding little-endian float32 bytes. ``:`` is outside base64, so no
#: sealed JSON vector starts with it.
PACKED_PREFIX = "f4:"

#: Told how many rows an indexing pass has embedded, of how many it has to.
ProgressReport = Callable[[int, int], None]


class EmbeddedRow(Protocol):
    """A table row that carries a sealed embedding."""

    embedding_enc: str | None
    embedding_model: str | None
    embedding_dim: int | None


@dataclass(frozen=True)
class EmbeddingBatch:
    """Vectors plus the provenance every stored vector records (`EMB-2`)."""

    vectors: list[list[float]]
    model: str
    dim: int


@runtime_checkable
class Embedder(Protocol):
    async def is_available(self, owner_id: str) -> bool: ...

    async def embed(self, owner_id: str, texts: list[str]) -> EmbeddingBatch: ...


class EmbeddingSpecSource(Protocol):
    """What the embedder needs from the model registry."""

    async def resolve_embedding_spec(self, owner_id: str) -> EndpointSpec: ...


class RegistryEmbedder:
    """Embeds via the operator's configured ``embedding``-role endpoint. With a ``gate``, a
    batch waits its turn there; one text is a search somebody is waiting on, so it doesn't."""

    def __init__(self, registry: EmbeddingSpecSource, gate: EndpointGate | None = None) -> None:
        self._registry: EmbeddingSpecSource = registry
        self._gate: EndpointGate | None = gate

    async def is_available(self, owner_id: str) -> bool:
        try:
            _ = await self._registry.resolve_embedding_spec(owner_id)
            return True
        except DegradedCapabilityError:
            return False

    async def embed(self, owner_id: str, texts: list[str]) -> EmbeddingBatch:
        # Raises DegradedCapabilityError when unconfigured — the caller degrades.
        spec = await self._registry.resolve_embedding_spec(owner_id)
        endpoint = spec.gate_endpoint()
        if self._gate is None or endpoint is None or len(texts) == 1:
            return await self._embed(spec, texts)
        async with self._gate.request(endpoint):
            # Followed so it counts as work on the server; its speed compares with nothing.
            work = self._gate.governor.sent(endpoint, context_tokens=0, before_tokens=0)
            try:
                return await self._embed(spec, texts)
            finally:
                work.discarded()

    @staticmethod
    async def _embed(spec: EndpointSpec, texts: list[str]) -> EmbeddingBatch:
        # The client refuses a None key, so a keyless local server gets one it ignores. It is
        # built per call because the spec changes when the embedding role is rebound.
        async with AsyncOpenAI(base_url=spec.base_url, api_key=spec.api_key or "unused") as client:
            try:
                response = await client.embeddings.create(model=spec.model, input=texts)
            except APIConnectionError as exc:
                # A local server that isn't started is ordinary, so it degrades as
                # `probe_embedding` does. One line in the log, since the operator can fix it.
                logger.warning(
                    "embedding endpoint %s is unreachable — semantic recall is off until "
                    + "it is back; keyword recall still covers these messages",
                    spec.base_url,
                )
                raise DegradedCapabilityError(
                    f"couldn't reach embedding endpoint {spec.base_url!r}"
                ) from exc
        vectors = [item.embedding for item in response.data]
        dim = len(vectors[0]) if vectors else 0
        return EmbeddingBatch(vectors=vectors, model=spec.model, dim=dim)


async def embed_query(
    embedder: Embedder, owner_id: str, query: str
) -> tuple[np.ndarray | None, str | None]:
    """Embed a single query for hybrid recall, returning ``(vector, model)``.

    A degraded embedder (no endpoint, or a query that can't embed) yields
    ``(None, None)`` so the caller collapses to keyword-only — the `EMB-2`
    fallback shared by every recall path."""
    try:
        batch = await embedder.embed(owner_id, [query])
    except DegradedCapabilityError:
        return None, None
    except Exception:
        # A transient embedder failure (timeout, 5xx) is "semantic search
        # unavailable" too — degrade to keyword rather than failing the recall.
        logger.exception("query embedding failed; falling back to keyword recall")
        return None, None
    return np.asarray(batch.vectors[0], dtype=np.float64), batch.model


def encode_vector(vault: Vault, vector: Sequence[float] | NDArray[np.float32]) -> str:
    """Seal a float vector for storage (the inverse of :func:`decode_vector`)."""
    sealed = vault.encrypt_bytes(np.asarray(vector, dtype="<f4").tobytes())
    return PACKED_PREFIX + base64.b64encode(sealed).decode()


def decode_vector(vault: Vault, embedding_enc: str) -> NDArray[np.float32]:
    """Open a sealed embedding, packed or JSON, back into its float32 vector.

    Raises:
        ValueError: the value decrypts but is not a vector.
    """
    if not embedding_enc.startswith(PACKED_PREFIX):
        values = _VECTOR.validate_json(vault.decrypt_str(embedding_enc))
        return np.asarray(values, dtype=np.float32)
    sealed = base64.b64decode(embedding_enc.removeprefix(PACKED_PREFIX), validate=True)
    return np.frombuffer(vault.decrypt_bytes(sealed), dtype="<f4").astype(np.float32)


def needs_embedding(model_cls: type[EmbeddedRow], current_model: str | None) -> ColumnElement[bool]:
    """The rows a (re-)indexing pass embeds: those with no vector and, when
    ``current_model`` is given, those another model wrote."""
    missing = col(model_cls.embedding_enc).is_(None)
    if current_model is None:
        return missing
    return or_(missing, col(model_cls.embedding_model) != current_model)


async def embed_and_seal_rows(
    *,
    engine: Engine,
    vault: Vault,
    embedder: Embedder,
    owner_id: str,
    model_cls: type[EmbeddedRow],
    pending: list[tuple[str, str]],
    batch_size: int = 64,
    uncounted: list[tuple[str, str]] | None = None,
    on_progress: ProgressReport | None = None,
) -> int:
    """Embed ``(row_id, text)`` pairs in batches and seal each vector back onto its row.
    Best-effort: a degraded or failing embedder leaves the rest for next time.

    Returns how many rows of ``pending`` were sealed. ``uncounted`` rows are sealed too but
    left out of that number, so a caller can't learn that private rows exist.
    ``on_progress`` hears the number and ``pending``'s length, at the start and after each
    batch."""
    if on_progress is not None:
        on_progress(0, len(pending))
    if uncounted:
        _ = await embed_and_seal_rows(
            engine=engine,
            vault=vault,
            embedder=embedder,
            owner_id=owner_id,
            model_cls=model_cls,
            pending=uncounted,
            batch_size=batch_size,
        )
    embedded = 0
    for start in range(0, len(pending), batch_size):
        chunk = pending[start : start + batch_size]
        try:
            batch = await embedder.embed(owner_id, [text for _id, text in chunk])
        except DegradedCapabilityError:
            break  # embedder went away mid-run — leave the rest for next time
        except Exception:
            logger.exception("embedding rows failed; leaving the rest for next time")
            break
        # Seal up front so the DB closure only carries plain row updates.
        updates = [
            (rid, encode_vector(vault, vector), batch.model, batch.dim)
            for (rid, _text), vector in zip(chunk, batch.vectors, strict=False)
        ]

        def write(session: Session, updates: list[tuple[str, str, str, int]] = updates) -> None:
            for rid, vector_enc, model, dim in updates:
                row = session.get(model_cls, rid)
                if row is not None:
                    row.embedding_enc = vector_enc
                    row.embedding_model = model
                    row.embedding_dim = dim

        await in_session(engine, write)
        embedded += len(chunk)
        if on_progress is not None:
            on_progress(embedded, len(pending))
    return embedded


async def probe_embedding(spec: EndpointSpec) -> int:
    """One real ``/embeddings`` call to confirm an endpoint+model actually serves
    vectors — the bind-time check the ``embedding`` role lacked, so a chat model (or
    an unreachable server) can't be silently bound and degrade recall to keyword-only.

    Returns the vector dimension. Raises :class:`DegradedCapabilityError` when the
    endpoint can't be reached, or when it answers but returns no usable vector (not an
    embeddings model). The two cases carry distinct messages so the operator can tell
    a wrong model from a down server."""
    async with AsyncOpenAI(base_url=spec.base_url, api_key=spec.api_key or "unused") as client:
        try:
            response = await client.embeddings.create(model=spec.model, input=["probe"])
        except APIConnectionError as exc:
            raise DegradedCapabilityError(
                f"couldn't reach endpoint {spec.base_url!r} to validate the embedding model"
            ) from exc
        except Exception as exc:
            message = (
                f"model {spec.model!r} did not accept an embeddings request "
                "(is it an embeddings model?)"
            )
            raise DegradedCapabilityError(message) from exc
    if not response.data or not response.data[0].embedding:
        raise DegradedCapabilityError(
            f"model {spec.model!r} returned no vector — not an embeddings model"
        )
    return len(response.data[0].embedding)
