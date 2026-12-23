"""The background pass that rewrites JSON embedding vectors in the packed float32 form."""

from __future__ import annotations

import asyncio
import logging

from cryptography.exceptions import InvalidTag
from sqlalchemy import Engine
from sqlmodel import Session, col, select, update

from core.db import in_session
from core.vault import Vault, VaultLocked
from models.conversation import Message
from models.corpus import CorpusChunk
from models.memory import Memory
from runs import RunRegistry
from services.embeddings import PACKED_PREFIX, decode_vector, encode_vector

logger = logging.getLogger(__name__)

_BATCH = 100
_PAUSE_S = 0.05
_BUSY_POLL_S = 0.5


async def pack_legacy_vectors(
    engine: Engine, vault: Vault, runs: RunRegistry, owner_id: str
) -> int:
    """Rewrite every JSON vector as packed float32, in small batches between runs.

    Returns how many rows were rewritten. Ends early when the vault locks. A row that
    can't be decoded is left as it is.
    """
    packed = 0
    for model_cls in (Memory, CorpusChunk, Message):
        after = ""
        while True:
            while runs.working(owner_id):
                await asyncio.sleep(_BUSY_POLL_S)
            if not vault.is_unlocked:
                return packed
            try:
                last, count = await _pack_batch(engine, vault, model_cls, after)
            except VaultLocked:
                return packed
            except Exception:
                logger.exception("vector packing: %s failed", model_cls.__tablename__)
                break
            packed += count
            if last is None:
                break
            after = last
            await asyncio.sleep(_PAUSE_S)
    if packed:
        logger.info("vector packing: packed %d stored vectors", packed)
    return packed


async def _pack_batch(
    engine: Engine,
    vault: Vault,
    model_cls: type[Memory] | type[CorpusChunk] | type[Message],
    after: str,
) -> tuple[str | None, int]:
    """Pack the next legacy rows by id; returns the last id seen (None when none are left)."""

    def work(session: Session) -> tuple[str | None, int]:
        sealed = col(model_cls.embedding_enc)
        rows = session.exec(
            select(model_cls.id, model_cls.embedding_enc)
            .where(
                col(model_cls.id) > after,
                sealed.is_not(None),
                ~sealed.startswith(PACKED_PREFIX, autoescape=True),
            )
            .order_by(col(model_cls.id))
            .limit(_BATCH)
        ).all()
        count = 0
        for row_id, old in rows:
            if old is None:
                continue
            try:
                new = encode_vector(vault, decode_vector(vault, old))
            except InvalidTag, ValueError:
                # No traceback: a validation error quotes the decrypted value.
                logger.warning(
                    "vector packing: %s row %s is unreadable", model_cls.__tablename__, row_id
                )
                continue
            # Matching the old value keeps a concurrent re-embed's vector.
            result = session.exec(
                update(model_cls)
                .where(col(model_cls.id) == row_id, sealed == old)
                .values(embedding_enc=new)
            )
            count += result.rowcount
        return (rows[-1][0] if rows else None), count

    return await in_session(engine, work)
