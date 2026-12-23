"""Long-term memory schema.

A memory is a fact or preference the operator wants recalled across
conversations. Recall is **by meaning** with a keyword fallback (`MEM-2`), so a
memory carries its embedding alongside its text.

Everything that derives from the memory's content is **encrypted at rest** under
the vault: the ``content`` itself (source of truth) and the ``embedding`` vector
(embeddings are invertible enough to leak the text, so they are sealed too —
this is why recall is brute-force-in-Python over the decrypted working set rather
than an in-DB plaintext ANN index). Structural metadata
(owner, timestamps, pinned, embedding provenance) stays in the clear so the DB
can order the timeline and segregate stale embeddings.

The embedding's **model + dimension are recorded** (`EMB-2`): when the operator
changes the embedding model, existing vectors are a different shape/space, so
recall can re-embed or skip them rather than compare across incompatible spaces.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar

from sqlmodel import Field

from models._backup import BackupSpec
from models._fields import new_id, utcnow
from models._table import Table


class Memory(Table, table=True):
    __tablename__: ClassVar[str] = "memories"
    # Exported under "memories" (`BACKUP-1`). Two memories are the same memory when they say
    # the same thing, so the decrypted content is the merge key; the vector derives from it
    # and is re-embedded on the importing host. An id is the memory's file name on the
    # exporting host, so an import takes a fresh one and is written out as a file there.
    __backup__: ClassVar[BackupSpec] = BackupSpec(
        section="memories",
        natural_key=("content_enc",),
        omit=("embedding_enc", "embedding_model", "embedding_dim"),
        fresh_ids=True,
    )

    # The memory's file name in the memory folder (``services/memory_files.py``); a row with
    # any other id is one the store has yet to write out as a file.
    id: str = Field(default_factory=new_id, primary_key=True)
    owner_id: str = Field(index=True)
    # AEAD ciphertext of the memory text (the source of truth).
    content_enc: str
    # AEAD ciphertext of the one-line catalog entry; None reads as the content's first line.
    description_enc: str | None = None
    # AEAD ciphertext of the embedding (`services.embeddings.encode_vector`); None when the
    # embedding capability was unavailable at write time (keyword-only recall).
    embedding_enc: str | None = None
    # Embedding provenance for EMB-2: which model/space produced the vector.
    embedding_model: str | None = None
    embedding_dim: int | None = None
    # Pinned memories are listed in the main agent's instructions every turn (MEM-4).
    pinned: bool = Field(default=False, index=True)
    created_at: datetime = Field(default_factory=utcnow, index=True)
    updated_at: datetime = Field(default_factory=utcnow)
