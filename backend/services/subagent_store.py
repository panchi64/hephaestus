"""Reading and writing the sub-agent register.

The only place ``models/subagent.py`` rows are shaped. The cap, the wake, the panel and
``subagent_read`` all read it, so none keeps a count or link of its own.

Tasks and reports are sealed on the way in and opened on the way out, like a conversation's
title: they are the agent's words about the operator's work.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import UTC, datetime

from pydantic import TypeAdapter
from sqlalchemy import Engine
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, func, or_, select

from core.callbacks import Callbacks
from core.db import in_session
from core.serde import as_utc
from core.vault import Vault
from models.parked_turn import ParkedTurnRecord
from models.subagent import SubagentRecord
from services.delegation_tree import DelegationTree
from services.subagents.launcher import BranchState, SubagentView

#: Statuses a sub-agent is still expected to report from. Both count against the cap: one
#: that waits on an answer would otherwise let the model pile up work behind the question.
#: ``stopped`` (cut off by a limit or a restart) holds no slot.
LIVE_STATUSES: frozenset[str] = frozenset({"running", "blocked"})

#: Statuses an agent gave itself in a report, which stands until it files another.
#: ``stopped`` is not one: its work is partial, so its next turn owes a report.
REPORTED_STATUSES: frozenset[str] = frozenset({"done", "failed", "blocked"})

#: How many replaced reports a row keeps.
_EARLIER_KEPT = 5

_REPORTS: TypeAdapter[tuple[str, ...]] = TypeAdapter(tuple[str, ...])


def _threads_of(row: SubagentRecord) -> frozenset[str]:
    return frozenset(
        (row.child_conversation_id, row.parent_conversation_id, row.root_conversation_id)
    ) - {""}


class SubagentStore:
    def __init__(self, db_engine: Engine, vault: Vault) -> None:
        self._db: Engine = db_engine
        self._vault: Vault = vault
        self._listeners: Callbacks[Collection[str]] = Callbacks("sub-agents changed")

    def on_change(self, listener: Callable[[Collection[str]], None]) -> None:
        """Call ``listener`` with the threads concerned when an agent is launched, forgotten
        or moves to another status: its own, its parent's and its tree's root."""
        self._listeners.add(listener)

    def _changed(self, threads: Collection[str]) -> None:
        if threads:
            self._listeners.fire(threads)

    async def record(
        self,
        *,
        subagent_id: str,
        owner_id: str,
        parent_conversation_id: str,
        root_conversation_id: str,
        depth: int,
        child_conversation_id: str,
        run_id: str,
        parent_run_id: str | None,
        spec_name: str,
        handle: str,
        task: str,
        workspace_policy: str,
        workspace_key: str | None,
        delegation_id: str | None,
        project_id: str | None = None,
        base_ref: str | None = None,
        ledger_prompt_message_id: str | None = None,
        agent_class: str = "",
        callsign: str = "",
        model_label: str = "",
        model_source: str = "",
    ) -> None:
        """Open a row for a sub-agent about to be submitted. A launch that then fails takes it
        back with :meth:`forget`."""
        row = SubagentRecord(
            id=subagent_id,
            owner_id=owner_id,
            parent_conversation_id=parent_conversation_id,
            root_conversation_id=root_conversation_id,
            depth=depth,
            child_conversation_id=child_conversation_id,
            run_id=run_id,
            parent_run_id=parent_run_id,
            spec_name=spec_name,
            handle=handle,
            agent_class=agent_class,
            callsign=callsign,
            task_enc=self._vault.encrypt_str(task),
            workspace_policy=workspace_policy,
            workspace_key=workspace_key,
            delegation_id=delegation_id,
            project_id=project_id,
            base_ref=base_ref,
            ledger_prompt_message_id=ledger_prompt_message_id,
            model_label=model_label,
            model_source=model_source,
        )
        threads = _threads_of(row)

        def work(session: Session) -> None:
            session.add(row)

        await in_session(self._db, work)
        self._changed(threads)

    async def settle(
        self,
        subagent_id: str,
        *,
        status: str,
        summary: str | None = None,
        error: str | None = None,
        context_used: int | None = None,
        context_window: int | None = None,
    ) -> None:
        """Close a row out. Idempotent: the run's terminal hook and an operator's cancel can
        both fire for one sub-agent. A ``summary`` that replaces another keeps it among the
        earlier reports."""
        summary_enc = None if summary is None else self._vault.encrypt_str(summary)
        error_enc = None if error is None else self._vault.encrypt_str(error)

        def work(session: Session) -> frozenset[str]:
            row = session.get(SubagentRecord, subagent_id)
            if row is None:
                return frozenset()
            row.status = status
            if summary is not None:
                if row.filed_status is None:
                    self._keep_earlier(row, summary)
                row.summary_enc = summary_enc
            row.filed_status = row.filed_cause = None
            row.standing_status = None
            if error_enc is not None:
                row.error_enc = error_enc
            if context_used is not None:
                row.context_used = context_used
            if context_window is not None:
                row.context_window = context_window
            row.ended_at = datetime.now(UTC)
            session.add(row)
            return _threads_of(row)

        self._changed(await in_session(self._db, work))

    async def hold_report(
        self, subagent_id: str, *, status: str, summary: str, cause: str | None = None
    ) -> None:
        """Store a filed report that is still to reach the agent's parent, so it outlives this
        process. :meth:`settle` closes the row once it is there. ``cause`` names the limit
        that had cut the agent off, if one had."""
        summary_enc = self._vault.encrypt_str(summary)

        def work(session: Session) -> None:
            row = session.get(SubagentRecord, subagent_id)
            if row is None:
                return
            self._keep_earlier(row, summary)
            row.summary_enc = summary_enc
            row.filed_status = status
            row.filed_cause = cause
            session.add(row)

        await in_session(self._db, work)

    def _keep_earlier(self, row: SubagentRecord, summary: str) -> None:
        """Move the report ``summary`` is about to replace to the earlier ones."""
        replaced = self._opened(row.summary_enc)
        if replaced is None or replaced == summary:
            return
        kept = (replaced, *self._earlier(row))[:_EARLIER_KEPT]
        row.earlier_reports_enc = self._vault.encrypt_str(_REPORTS.dump_json(kept).decode())

    async def get(self, subagent_id: str, owner_id: str) -> SubagentRecord | None:
        def work(session: Session) -> SubagentRecord | None:
            row = session.get(SubagentRecord, subagent_id)
            return row if row is not None and row.owner_id == owner_id else None

        return await in_session(self._db, work)

    async def by_child(self, conversation_id: str) -> SubagentRecord | None:
        """The record of the agent whose thread this is, or None for a thread nobody
        spawned."""

        def work(session: Session) -> SubagentRecord | None:
            return session.exec(
                select(SubagentRecord).where(
                    SubagentRecord.child_conversation_id == conversation_id
                )
            ).first()

        return await in_session(self._db, work)

    async def tree(self, root_conversation_id: str, owner_id: str) -> list[SubagentRecord]:
        """Every agent of one delegation tree, oldest first."""

        def work(session: Session) -> list[SubagentRecord]:
            rows = session.exec(
                select(SubagentRecord)
                .where(SubagentRecord.owner_id == owner_id)
                .where(SubagentRecord.root_conversation_id == root_conversation_id)
            ).all()
            return sorted(rows, key=lambda row: row.started_at)

        return await in_session(self._db, work)

    async def tree_of(self, conversation_id: str, owner_id: str) -> DelegationTree:
        """The delegation tree a thread is in, wherever in it the thread sits, read once.

        Rows with no root are always in it, since only their parent links say where they
        belong. An agent launched outside a thread has no root either, and heads a tree of its
        own, so an empty ``conversation_id`` reads all of the owner's agents.
        """
        spawned = aliased(SubagentRecord)
        root = select(
            func.coalesce(
                func.nullif(spawned.root_conversation_id, ""), spawned.parent_conversation_id
            )
        ).where(
            col(spawned.child_conversation_id) == conversation_id,
            col(spawned.owner_id) == owner_id,
        )

        def work(session: Session) -> DelegationTree:
            query = select(SubagentRecord).where(SubagentRecord.owner_id == owner_id)
            if conversation_id:
                query = query.where(
                    or_(
                        col(SubagentRecord.root_conversation_id).in_((conversation_id, "")),
                        col(SubagentRecord.root_conversation_id).in_(root),
                    )
                )
            rows = session.exec(query).all()
            return DelegationTree.from_rows(sorted(rows, key=lambda row: row.started_at))

        return await in_session(self._db, work)

    async def reopen(self, subagent_id: str, run_id: str, *, standing: str | None = None) -> None:
        """Mark an agent working again on a new run, after a message woke it. ``standing`` is
        the status it goes back to when that run owes no report."""

        def work(session: Session) -> frozenset[str]:
            row = session.get(SubagentRecord, subagent_id)
            if row is None:
                return frozenset()
            row.run_id = run_id
            row.status = "running"
            row.filed_status = row.filed_cause = None
            row.standing_status = standing
            row.ended_at = None
            session.add(row)
            return _threads_of(row)

        self._changed(await in_session(self._db, work))

    async def settle_worktree(self, conversation_id: str, outcome: BranchState) -> None:
        """Record what became of the worktree of the agent whose thread this is."""

        def work(session: Session) -> None:
            row = session.exec(
                select(SubagentRecord).where(
                    SubagentRecord.child_conversation_id == conversation_id
                )
            ).first()
            if row is not None:
                row.worktree_outcome = outcome
                session.add(row)

        await in_session(self._db, work)

    async def owe_report(self, subagent_id: str) -> None:
        """Make the agent's current turn owe a report, so its earlier status no longer stands."""

        def work(session: Session) -> None:
            row = session.get(SubagentRecord, subagent_id)
            if row is not None:
                row.standing_status = None
                session.add(row)

        await in_session(self._db, work)

    async def standing(self) -> list[SubagentRecord]:
        """Every row whose current turn owes no report."""

        def work(session: Session) -> list[SubagentRecord]:
            query = select(SubagentRecord).where(col(SubagentRecord.standing_status).is_not(None))
            return list(session.exec(query).all())

        return await in_session(self._db, work)

    async def restore(self, subagent_id: str, status: str, *, replacing: str = "running") -> None:
        """Put an agent that ended without reporting back to ``status``, unless its row has
        moved on from ``replacing`` meanwhile."""

        def work(session: Session) -> frozenset[str]:
            row = session.get(SubagentRecord, subagent_id)
            if row is None or row.status != replacing:
                return frozenset()
            row.status = status
            row.standing_status = None
            row.ended_at = datetime.now(UTC)
            session.add(row)
            return _threads_of(row)

        self._changed(await in_session(self._db, work))

    def _opened(self, sealed: str | None) -> str | None:
        return None if sealed is None else self._vault.decrypt_str(sealed)

    def _earlier(self, row: SubagentRecord) -> tuple[str, ...]:
        opened = self._opened(row.earlier_reports_enc)
        return () if opened is None else _REPORTS.validate_json(opened)

    async def by_run(self, run_id: str) -> SubagentRecord | None:
        """The sub-agent a Run belongs to, or None for an ordinary run; lets the terminal
        hook recognise one without a flag on the Run."""

        def work(session: Session) -> SubagentRecord | None:
            return session.exec(
                select(SubagentRecord).where(SubagentRecord.run_id == run_id)
            ).first()

        return await in_session(self._db, work)

    async def children(self, conversation_id: str, owner_id: str) -> list[SubagentRecord]:
        """The agents a thread spawned itself, newest first."""

        def work(session: Session) -> list[SubagentRecord]:
            rows = session.exec(
                select(SubagentRecord)
                .where(SubagentRecord.owner_id == owner_id)
                .where(SubagentRecord.parent_conversation_id == conversation_id)
            ).all()
            return sorted(rows, key=lambda row: row.started_at, reverse=True)

        return await in_session(self._db, work)

    async def descendants(self, conversation_id: str, owner_id: str) -> list[SubagentRecord]:
        """Every agent below a thread, at any depth, newest first."""
        return (await self.tree_of(conversation_id, owner_id)).newest_below(conversation_id)

    async def live(
        self, owner_id: str, *, root_conversation_id: str | None = None
    ) -> list[SubagentRecord]:
        """Every agent still expected to report, the owner's or one tree's — what the
        operator's cap counts."""

        def work(session: Session) -> list[SubagentRecord]:
            query = (
                select(SubagentRecord)
                .where(SubagentRecord.owner_id == owner_id)
                .where(col(SubagentRecord.status).in_(LIVE_STATUSES))
            )
            if root_conversation_id is not None:
                query = query.where(SubagentRecord.root_conversation_id == root_conversation_id)
            rows = session.exec(query).all()
            return sorted(rows, key=lambda row: row.started_at)

        return await in_session(self._db, work)

    async def at_work(self, owner_id: str, running: Collection[str]) -> list[SubagentRecord]:
        """Every live agent, and any whose own thread is in ``running``: a message from the
        operator starts a finished one without reopening its record."""

        def work(session: Session) -> list[SubagentRecord]:
            query = (
                select(SubagentRecord)
                .where(SubagentRecord.owner_id == owner_id)
                .where(
                    or_(
                        col(SubagentRecord.status).in_(LIVE_STATUSES),
                        col(SubagentRecord.child_conversation_id).in_(running),
                    )
                )
            )
            return list(session.exec(query).all())

        return await in_session(self._db, work)

    async def callsigns_of(self, owner_id: str, agent_class: str) -> list[str]:
        """Every callsign the owner's agents of ``agent_class`` have carried."""

        def work(session: Session) -> list[str]:
            query = (
                select(SubagentRecord.callsign)
                .where(SubagentRecord.owner_id == owner_id)
                .where(SubagentRecord.agent_class == agent_class)
            )
            return [callsign for callsign in session.exec(query).all() if callsign]

        return await in_session(self._db, work)

    async def forget(self, subagent_ids: list[str]) -> None:
        """Delete these rows, because the thread above them is gone."""

        def work(session: Session) -> frozenset[str]:
            threads: set[str] = set()
            for subagent_id in subagent_ids:
                row = session.get(SubagentRecord, subagent_id)
                if row is not None:
                    threads |= _threads_of(row)
                    session.delete(row)
            return frozenset(threads)

        self._changed(await in_session(self._db, work))

    async def stranded(self, before: datetime) -> list[SubagentRecord]:
        """Every row spawned ``before`` this process that still says ``running`` with no
        parked run to resume: work that ended with an earlier process, or that waits on an
        agent whose work did. Also one whose filed report never reached its parent. One
        ``blocked`` on a question needs no run and is not here."""

        def work(session: Session) -> list[SubagentRecord]:
            parked = set(session.exec(select(ParkedTurnRecord.run_id)).all())
            rows = session.exec(
                select(SubagentRecord).where(
                    or_(
                        col(SubagentRecord.status) == "running",
                        col(SubagentRecord.filed_status).is_not(None),
                    )
                )
            ).all()
            return [
                row for row in rows if row.run_id not in parked and as_utc(row.started_at) < before
            ]

        return await in_session(self._db, work)

    def view(
        self,
        row: SubagentRecord,
        *,
        status: str | None = None,
        context_used: int | None = None,
        context_window: int | None = None,
    ) -> SubagentView:
        """A row as its readers see it, unsealed.

        A caller holding the live Run may override ``status`` and the context figures, whose
        in-flight numbers are newer than the stored ones.
        """
        return SubagentView(
            subagent_id=row.id,
            conversation_id=row.child_conversation_id,
            run_id=row.run_id,
            name=row.spec_name,
            # A row that predates the column and missed its backfill is named after its spec.
            handle=row.handle or row.spec_name,
            callsign=row.callsign,
            agent_class=row.agent_class,
            task=self._vault.decrypt_str(row.task_enc),
            parent_conversation_id=row.parent_conversation_id,
            depth=row.depth,
            status=status or row.status,
            summary=self._opened(row.summary_enc),
            earlier_reports=self._earlier(row),
            error=self._opened(row.error_enc),
            context_used=context_used if context_used is not None else row.context_used,
            context_window=(context_window if context_window is not None else row.context_window),
            model_label=row.model_label,
            model_source=row.model_source,
            started_at=row.started_at,
            ended_at=row.ended_at,
        )
