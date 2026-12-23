"""Corpus sources over what the platform itself wrote: thread work summaries and sub-agent
reports. A feature adds its own through :class:`RecordAdapter`.

Each is a short sealed text on an existing row, so each is a :class:`RecallCollection`
over that row ranked by BM25 alone. They carry no embeddings; adding them would mean a
vector column and an embed-on-write path for every one of them.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import datetime
from typing import override

import numpy as np
from sqlalchemy import ColumnElement, Engine, func, or_
from sqlmodel import Session, col, select
from sqlmodel.sql.expression import SelectOfScalar

from core.db import in_session
from core.vault import Vault
from models.conversation import Conversation
from models.subagent import SubagentRecord
from services.conversation_search import snippet
from services.corpus.adapter import (
    CorpusDocument,
    CorpusHit,
    SourceAdapter,
    SourceStatus,
    resting_status,
)
from services.recall_index import Collection, Doc, Loaded, Query, RecallIndex
from services.sealing import open_sealed

#: A record's full text by id, or None when it is not the owner's.
type ReadText = Callable[[Session, Vault, str, str], str | None]
#: The owner's record ids that belong to a private thread. Read fresh on every query, since
#: filing a thread in or out changes none of the record's own index stamps.
type PrivateIds = Callable[[Session, str], frozenset[str]]


@dataclass(frozen=True)
class RecordMeta:
    title: str
    #: Hidden from search (an ephemeral thread's summary), still readable by ref.
    hidden: bool = False


class SummaryCollection(Collection[RecordMeta]):
    name: str = "work-summaries"

    @staticmethod
    def _owned(owner_id: str) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
        return (
            col(Conversation.owner_id) == owner_id,
            col(Conversation.work_summary_enc).is_not(None),
        )

    @override
    def signature(self, session: Session, owner_id: str) -> Hashable:
        stmt = (
            select(Conversation.ephemeral, func.count(), func.max(Conversation.work_summary_at))
            .where(*self._owned(owner_id))
            .group_by(col(Conversation.ephemeral))
        )
        return frozenset(session.exec(stmt).all())

    @override
    def stamps(self, session: Session, owner_id: str) -> dict[str, Hashable]:
        stmt = select(Conversation.id, Conversation.work_summary_at, Conversation.ephemeral).where(
            *self._owned(owner_id)
        )
        return {cid: (at, ephemeral) for cid, at, ephemeral in session.exec(stmt).all()}

    @override
    def load(
        self, session: Session, vault: Vault, owner_id: str, ids: list[str]
    ) -> list[Loaded[RecordMeta]]:
        rows = session.exec(select(Conversation).where(col(Conversation.id).in_(ids))).all()
        return [
            Loaded(
                Doc(
                    row.id,
                    row.work_summary_at,
                    RecordMeta(
                        open_sealed(vault, row.title_enc, row.title) or "(untitled thread)",
                        row.ephemeral,
                    ),
                ),
                vault.decrypt_str(row.work_summary_enc),
            )
            for row in rows
            if row.work_summary_enc is not None
        ]


class ReportCollection(Collection[RecordMeta]):
    name: str = "agent-reports"

    @staticmethod
    def _owned(owner_id: str) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
        return (
            col(SubagentRecord.owner_id) == owner_id,
            col(SubagentRecord.summary_enc).is_not(None),
        )

    @override
    def signature(self, session: Session, owner_id: str) -> Hashable:
        stmt = select(func.count(), func.max(SubagentRecord.ended_at)).where(*self._owned(owner_id))
        return tuple(session.exec(stmt).one())

    @override
    def stamps(self, session: Session, owner_id: str) -> dict[str, Hashable]:
        stmt = select(SubagentRecord.id, SubagentRecord.ended_at).where(*self._owned(owner_id))
        return dict(session.exec(stmt).all())

    @override
    def load(
        self, session: Session, vault: Vault, owner_id: str, ids: list[str]
    ) -> list[Loaded[RecordMeta]]:
        rows = session.exec(select(SubagentRecord).where(col(SubagentRecord.id).in_(ids))).all()
        return [
            Loaded(
                Doc(row.id, row.ended_at, RecordMeta(f"{row.handle} ({row.spec_name})")),
                f"{vault.decrypt_str(row.task_enc)}\n\n{vault.decrypt_str(row.summary_enc)}",
            )
            for row in rows
            if row.summary_enc is not None
        ]


class RecordAdapter(SourceAdapter):
    """A corpus source over one :class:`RecordMeta` collection. Records of a private thread
    are never searched or read, open area or not."""

    def __init__(
        self,
        engine: Engine,
        vault: Vault,
        collection: Collection[RecordMeta],
        *,
        source_kind: str,
        source_id: str,
        label: str,
        read_text: ReadText,
        private_ids: PrivateIds | None = None,
        hidden_ids: PrivateIds | None = None,
    ) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault
        self._collection: Collection[RecordMeta] = collection
        self._index: RecallIndex = RecallIndex(engine, vault)
        self._label: str = label
        self._read_text: ReadText = read_text
        self._private_ids: PrivateIds = private_ids or (lambda _session, _owner: frozenset())
        self._hidden_ids: PrivateIds = hidden_ids or (lambda _session, _owner: frozenset())
        self.source_kind: str = source_kind
        self.SOURCE_ID: str = source_id

    @override
    async def retrieve(
        self,
        owner_id: str,
        query: str,
        query_vec: np.ndarray | None,
        query_model: str | None,
        query_tokens: set[str],
        *,
        limit: int,
        since: datetime | None = None,
        include_private: bool = False,
    ) -> list[CorpusHit]:
        private = await in_session(
            self._engine, lambda session: self._private_ids(session, owner_id)
        )
        ranked = await self._index.search(
            self._collection,
            owner_id,
            Query(query_tokens, None, None),
            limit=limit,
            keep=lambda doc: (
                not doc.meta.hidden
                and doc.id not in private
                and (since is None or (doc.at is not None and doc.at >= since))
            ),
        )
        texts = await in_session(
            self._engine,
            lambda session: {
                hit.doc.id: self._read_text(session, self._vault, owner_id, hit.doc.id)
                for hit in ranked
            },
        )
        return [
            CorpusHit(
                gid=f"{self.SOURCE_ID}:{hit.doc.id}",
                source_id=self.SOURCE_ID,
                ref=hit.doc.id,
                text=snippet(texts[hit.doc.id] or "", query_tokens),
                score=hit.score,
                matched_by=hit.matched_by,
                at=hit.doc.at,
                title=hit.doc.meta.title,
            )
            for hit in ranked
            if texts.get(hit.doc.id)
        ]

    @override
    async def read(
        self, owner_id: str, ref: str, *, include_private: bool = False
    ) -> CorpusDocument | None:
        docs = {doc.id: doc for doc in await self._index.docs(self._collection, owner_id)}
        doc = docs.get(ref)
        if doc is None:
            return None

        def work(session: Session) -> str | None:
            if ref in self._private_ids(session, owner_id):
                return None
            return self._read_text(session, self._vault, owner_id, ref)

        text = await in_session(self._engine, work)
        if text is None:
            return None
        return CorpusDocument(title=doc.meta.title, text=text, at=doc.at)

    @override
    async def status(self, owner_id: str, *, include_private: bool = False) -> SourceStatus:
        del include_private  # private records are never searched, so never counted

        def work(session: Session) -> int:
            ids = self._collection.stamps(session, owner_id).keys()
            unlisted = self._private_ids(session, owner_id) | self._hidden_ids(session, owner_id)
            return len(ids - unlisted)

        count = await in_session(self._engine, work)
        return SourceStatus(
            source_id=self.SOURCE_ID,
            kind="surface",
            label=self._label,
            doc_count=count,
            status=resting_status(count),
            last_indexed_at=None,
        )


def _summary_text(session: Session, vault: Vault, owner_id: str, ref: str) -> str | None:
    row = session.get(Conversation, ref)
    if row is None or row.owner_id != owner_id or row.work_summary_enc is None:
        return None
    return vault.decrypt_str(row.work_summary_enc)


def _report_text(session: Session, vault: Vault, owner_id: str, ref: str) -> str | None:
    row = session.get(SubagentRecord, ref)
    if row is None or row.owner_id != owner_id or row.summary_enc is None:
        return None
    return (
        f"Task: {vault.decrypt_str(row.task_enc)}\n\nReport:\n{vault.decrypt_str(row.summary_enc)}"
    )


def _private_thread_ids(owner_id: str) -> SelectOfScalar[str]:
    return select(Conversation.id).where(
        Conversation.owner_id == owner_id, col(Conversation.private).is_(True)
    )


def _private_threads(session: Session, owner_id: str) -> frozenset[str]:
    return frozenset(session.exec(_private_thread_ids(owner_id)).all())


def _ephemeral_threads(session: Session, owner_id: str) -> frozenset[str]:
    return frozenset(
        session.exec(
            select(Conversation.id).where(
                Conversation.owner_id == owner_id, col(Conversation.ephemeral).is_(True)
            )
        ).all()
    )


def _private_reports(session: Session, owner_id: str) -> frozenset[str]:
    """Reports delivered to a private thread or written in one, and any whose launching
    thread is gone: deleting a thread drops its reports, so one left over failed to go, and
    nothing says whether its thread was private."""
    threads = _private_thread_ids(owner_id)
    existing = select(Conversation.id).where(
        col(Conversation.id) == col(SubagentRecord.parent_conversation_id)
    )
    return frozenset(
        session.exec(
            select(SubagentRecord.id).where(
                SubagentRecord.owner_id == owner_id,
                or_(
                    col(SubagentRecord.parent_conversation_id).in_(threads),
                    col(SubagentRecord.child_conversation_id).in_(threads),
                    ~existing.exists(),
                ),
            )
        ).all()
    )


def record_adapters(engine: Engine, vault: Vault) -> list[RecordAdapter]:
    return [
        RecordAdapter(
            engine,
            vault,
            SummaryCollection(),
            source_kind="summaries",
            source_id="surf-summaries",
            label="Work summaries",
            read_text=_summary_text,
            private_ids=_private_threads,
            hidden_ids=_ephemeral_threads,
        ),
        RecordAdapter(
            engine,
            vault,
            ReportCollection(),
            source_kind="reports",
            source_id="surf-reports",
            label="Sub-agent reports",
            read_text=_report_text,
            private_ids=_private_reports,
        ),
    ]
