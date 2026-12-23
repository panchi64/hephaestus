"""A thread's own settings and sealed text: titles, work summary, binding, permission level,
compaction override and context overhead.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import override

from sqlmodel import Session, col, select

from core.db import in_session
from core.exceptions import NotFoundError, gone
from models.conversation import Conversation
from models.thread_worktree import ThreadWorktree
from runs.overhead import TurnOverhead
from services.delegation_tree import ThreadTree
from services.permissions import PermissionLevel, permission_level
from services.reasoning import parse_effort
from services.sealing import open_sealed
from services.workspace import DELEGATION_SEP

from .core import StoreCore
from .records import ConversationBinding, ModelChoice


def _has_worktree(session: Session, conversation_id: str) -> bool:
    row = session.exec(
        select(ThreadWorktree.id).where(ThreadWorktree.conversation_id == conversation_id)
    ).first()
    return row is not None


def _lease_root(session: Session, conversation: Conversation) -> str | None:
    """The thread a spawned agent's leases are read from, or None for a thread of its own."""
    if conversation.parent_id is None:
        return None
    key = conversation.workspace_key or ""
    if key:
        return key.partition(DELEGATION_SEP)[0]
    parent = session.get(Conversation, conversation.parent_id)
    parent_key = (parent.workspace_key or "") if parent is not None else ""
    return parent_key.partition(DELEGATION_SEP)[0] or conversation.parent_id


def _shares_workspace(session: Session, conversation: Conversation) -> bool:
    """Whether a spawned thread's workspace key is the one its parent works under."""
    if conversation.parent_id is None or not conversation.workspace_key:
        return False
    parent = session.get(Conversation, conversation.parent_id)
    parent_key = parent.workspace_key if parent is not None else None
    return conversation.workspace_key == (parent_key or conversation.parent_id)


class MetadataMixin(StoreCore):
    async def set_title(self, conversation_id: str, title: str | None) -> None:
        """Rename a conversation (and bump its updated_at)."""
        title_enc = self._seal_title(title)

        def work(session: Session) -> None:
            conversation = session.get(Conversation, conversation_id)
            if conversation is not None:
                conversation.title_enc = title_enc
                # A rename supersedes any legacy cleartext this row still carried, so drop
                # it here rather than leaving the old name readable until the backfill runs.
                conversation.title = None
                conversation.updated_at = datetime.now(UTC)

        await in_session(self._engine, work)
        self._listed(conversation_id)

    async def set_title_if_absent(self, conversation_id: str, title: str) -> bool:
        """Set the title only when the conversation has none yet; return whether it
        was applied. This is the authoritative "fill, don't overwrite" guard for
        auto-titling — it can never clobber a name the operator chose, and a caller
        only announces the title when this returns True. Atomic within one session
        (check-and-set), so it is safe against a concurrent rename."""

        title_enc = self._vault.encrypt_str(title)

        def work(session: Session) -> bool:
            conversation = session.get(Conversation, conversation_id)
            # "Has a name already" is asked of the *effective* title, so a legacy
            # cleartext name still blocks an auto-title from clobbering it.
            if conversation is None or (self._open_title(conversation) or "").strip():
                return False
            conversation.title_enc = title_enc
            conversation.title = None
            conversation.updated_at = datetime.now(UTC)
            return True

        applied = await in_session(self._engine, work)
        if applied:
            self._listed(conversation_id)
        return applied

    @override
    def _open_work_summary(self, conversation: Conversation) -> str | None:
        """The thread's work summary on its way out.

        Through the same sealed-column reader the title uses, with no legacy cleartext to
        fall back to: the column was born sealed, so there is no half-migrated state here
        and ``None`` means only "never summarized". Sharing the reader rather than calling
        the vault directly keeps one answer to "how is a sealed column opened" — the day a
        row can be sealed under an older key, this reads it the way the title does."""
        return open_sealed(self._vault, conversation.work_summary_enc, None)

    async def set_work_summary(
        self, conversation_id: str, summary: str | None, *, as_of: datetime | None = None
    ) -> None:
        """Store this thread's work summary, replacing whatever was there.

        ``None`` clears it: the thread was checked and is too short to summarize.
        ``as_of`` is when the summarized history was read; a later edit to the thread
        leaves it stale. It defaults to now.

        Unlike the title there is no operator-authored version to protect, so this always
        replaces. ``updated_at`` is not bumped: the staleness rule and the idle window are
        both read off it."""
        summary_enc = None if summary is None else self._vault.encrypt_str(summary)
        generated_at = as_of or datetime.now(UTC)

        def work(session: Session) -> None:
            conversation = session.get(Conversation, conversation_id)
            if conversation is not None:
                conversation.work_summary_enc = summary_enc
                conversation.work_summary_at = generated_at

        await in_session(self._engine, work)
        self._listed(conversation_id)

    @override
    async def binding(self, conversation_id: str) -> ConversationBinding:
        """This thread's binding — the facts a run needs to know where it works and how far
        it may go, read together so no path can pick up one and default the others.

        A missing conversation reads as an unfiled sandbox thread at the default level,
        which is the same answer a stateless turn gets and the safe one: a sandbox never
        touches the host.

        A spawned agent works under the leases of the thread at the top of its workspace,
        so it may write what that thread may. It works in that thread's worktree when it
        shares its files, and in a worktree of its own when its key names a delegation.
        """

        def work(session: Session) -> ConversationBinding:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None:
                return ConversationBinding()
            holder, delegated, _ = (conversation.workspace_key or "").partition(DELEGATION_SEP)
            filed = conversation.project_id is not None
            if delegated:
                worktree = filed
            else:
                worktree = filed and _has_worktree(session, holder or conversation_id)
            leases_from = _lease_root(session, conversation)
            # The level is a plain string, so an unrecognised value (a restored backup from
            # a future version, a hand-edited row) is normalised towards the answer that
            # does least.
            return ConversationBinding(
                project_id=conversation.project_id,
                worktree=worktree,
                leases_from=leases_from,
                checkout_read_only=leases_from is not None and _has_worktree(session, leases_from),
                permission=permission_level(conversation.permission_level),
                agent_name=conversation.agent_name,
                effort=parse_effort(conversation.effort),
                workspace_key=conversation.workspace_key or "",
                spawned=conversation.parent_id is not None,
                shares_workspace=_shares_workspace(session, conversation),
                model_choice=(
                    None
                    if conversation.model_role is None
                    else ModelChoice(
                        role=conversation.model_role,
                        endpoint_id=conversation.model_endpoint_id,
                        model=conversation.model_name,
                    )
                ),
            )

        return await in_session(self._engine, work)

    async def is_hidden(self, conversation_id: str) -> bool:
        """Whether this thread is kept out of the operator's listing.

        Exists for the one caller that has to know whether there is anywhere to send the
        operator: a notification is a deep link, and a thread they cannot find in their own
        session list is one the link lands them in with no way back. A conversation that no
        longer exists reads as hidden, which is the answer that says nothing rather than
        the one that announces a row nobody can open.
        """

        def work(session: Session) -> bool:
            conversation = session.get(Conversation, conversation_id)
            return True if conversation is None else bool(conversation.ephemeral)

        return await in_session(self._engine, work)

    async def open_worktree(self, conversation_id: str) -> bool:
        """Record that this thread works on its project in a worktree of its own, until
        :meth:`close_worktree`.

        False when the thread does not exist or has no project to check out.
        """

        def work(session: Session) -> bool:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None or conversation.project_id is None:
                return False
            held = session.exec(
                select(ThreadWorktree).where(ThreadWorktree.conversation_id == conversation_id)
            ).first()
            if held is None:
                session.add(
                    ThreadWorktree(
                        owner_id=conversation.owner_id,
                        conversation_id=conversation_id,
                        project_id=conversation.project_id,
                    )
                )
            return True

        return await in_session(self._engine, work)

    async def close_worktree(self, conversation_id: str) -> None:
        """Forget this thread's worktree, once it is merged or discarded."""

        def work(session: Session) -> None:
            for row in session.exec(
                select(ThreadWorktree).where(ThreadWorktree.conversation_id == conversation_id)
            ).all():
                session.delete(row)

        await in_session(self._engine, work)

    async def set_permission_level(self, conversation_id: str, level: str) -> PermissionLevel:
        """Move this thread to ``level``, returning what it is now.

        The one binding fact that moves after creation, and the reason it is a plain write
        rather than a new row: the level is the operator's live control, changed by sending
        at a different level or by accepting a plan, and a thread mid-flight keeps every
        other thing about itself. A run already in progress is unaffected — it carries the
        level it started with on its own binding, so a switch lands on the next turn rather
        than halfway through this one.

        Deliberately does not bump ``updated_at``: choosing what the model may do next is
        not activity in the thread, the same reasoning the compaction override follows.
        """
        resolved = permission_level(level)

        def work(session: Session) -> None:
            conversation = session.get(Conversation, conversation_id)
            if conversation is not None:
                conversation.permission_level = resolved

        await in_session(self._engine, work)
        self._level_listeners.fire(conversation_id, resolved)
        return resolved

    def on_level_change(self, listener: Callable[[str, str], None]) -> None:
        """Call ``listener`` with a thread and its new level each time the level is set,
        for what was granted at the old level and is still running (the egress gate)."""
        self._level_listeners.add(listener)

    async def set_effort(self, conversation_id: str, effort: str | None) -> None:
        """Run this thread's chat turns at ``effort`` from its next turn; None falls back to
        the endpoint's. Like the level, a choice about what runs next, not activity."""

        def work(session: Session) -> None:
            conversation = session.get(Conversation, conversation_id)
            if conversation is not None:
                conversation.effort = effort

        await in_session(self._engine, work)

    async def set_agent_name(self, conversation_id: str, agent_name: str | None) -> None:
        """Run ``agent_name`` on this thread from its next turn. None is the default agent.
        Like the level, a choice about what runs next rather than activity in the thread."""

        def work(session: Session) -> None:
            conversation = session.get(Conversation, conversation_id)
            if conversation is not None:
                conversation.agent_name = agent_name

        await in_session(self._engine, work)
        self._listed(conversation_id)

    async def is_private(self, conversation_id: str) -> bool:
        """Whether the thread is filed in the Private area, or was when this process deleted
        it. False for any other that doesn't exist."""

        def work(session: Session) -> bool:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None:
                return conversation_id in self._deleted_private
            return conversation.private

        return await in_session(self._engine, work)

    async def private_among(self, conversation_ids: list[str]) -> frozenset[str]:
        """Which of these threads :meth:`is_private` holds for."""
        if not conversation_ids:
            return frozenset()

        def work(session: Session) -> frozenset[str]:
            deleted = self._deleted_private.keys() & set(conversation_ids)
            return self._still_deleted(session, deleted) | frozenset(
                session.exec(
                    select(Conversation.id).where(
                        col(Conversation.id).in_(conversation_ids),
                        col(Conversation.private).is_(True),
                    )
                ).all()
            )

        return await in_session(self._engine, work)

    async def set_private(self, conversation_id: str, private: bool) -> set[str]:
        """File the thread's whole spawn family, from its root down, in or out of the
        Private area. Returns the family's ids.

        A parent holds its children's tasks and reports, and a child of a private thread
        must stay private, so a family never splits across the area.
        """

        def work(session: Session) -> set[str]:
            family = _family(session, conversation_id)
            for member in family:
                member.private = private
            return {member.id for member in family}

        moved = await in_session(self._engine, work)
        self._moved(moved, private)
        return moved

    async def private_ids(self, owner_id: str) -> frozenset[str]:
        """Every thread of ``owner_id``'s that :meth:`is_private` holds for."""

        def work(session: Session) -> frozenset[str]:
            deleted = {cid for cid, owner in self._deleted_private.items() if owner == owner_id}
            return self._still_deleted(session, deleted) | frozenset(
                session.exec(
                    select(Conversation.id).where(
                        Conversation.owner_id == owner_id, col(Conversation.private).is_(True)
                    )
                ).all()
            )

        return await in_session(self._engine, work)

    @staticmethod
    def _still_deleted(session: Session, conversation_ids: set[str]) -> frozenset[str]:
        """The ones with no row. A restored backup can bring a deleted thread back."""
        if not conversation_ids:
            return frozenset()
        back = session.exec(
            select(Conversation.id).where(col(Conversation.id).in_(conversation_ids))
        ).all()
        return frozenset(conversation_ids.difference(back))

    async def family_ids(self, conversation_id: str) -> set[str]:
        """The thread's whole spawn family, from its root down; empty if it doesn't exist."""

        def work(session: Session) -> set[str]:
            return {member.id for member in _family(session, conversation_id)}

        return await in_session(self._engine, work)

    async def open_child(self, conversation_id: str, owner_id: str) -> str:
        """List a spawned agent's thread beside its parent's. Returns the parent's id."""

        def work(session: Session) -> str:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None or conversation.owner_id != owner_id:
                raise gone("thread")
            if conversation.parent_id is None:
                raise NotFoundError("This isn't a sub-agent's thread.")
            conversation.ephemeral = False
            return conversation.parent_id

        parent_id = await in_session(self._engine, work)
        self._listed(conversation_id)
        return parent_id

    async def get_compaction_override(self, conversation_id: str) -> bool | None:
        """This conversation's auto-compaction override — ``None`` inherits the operator
        default, ``True``/``False`` force it on/off for this thread."""

        def work(session: Session) -> bool | None:
            conversation = session.get(Conversation, conversation_id)
            return conversation.auto_compact_override if conversation is not None else None

        return await in_session(self._engine, work)

    async def set_compaction_override(self, conversation_id: str, override: bool | None) -> None:
        """Set (or clear, with ``None``) this conversation's auto-compaction override.
        A quiet preference, so it deliberately does not bump ``updated_at`` (it isn't
        activity)."""

        def work(session: Session) -> None:
            conversation = session.get(Conversation, conversation_id)
            if conversation is not None:
                conversation.auto_compact_override = override

        await in_session(self._engine, work)

    async def get_overhead(self, conversation_id: str) -> TurnOverhead | None:
        """What this thread's last turn carried besides the conversation — the standing
        brief and the tool schemas, itemised.

        The half of the context readout that a cold load cannot measure: neither reaches
        the message history, so a reopened thread has only the footprint total without
        this. ``None`` for a thread that has not run a turn since this was recorded, and
        the breakdown is then absent rather than guessed."""

        def work(session: Session) -> dict[str, object] | None:
            conversation = session.get(Conversation, conversation_id)
            return conversation.context_overhead if conversation is not None else None

        return TurnOverhead.from_dict(await in_session(self._engine, work))

    async def set_overhead(self, conversation_id: str, overhead: TurnOverhead | None) -> None:
        """Record what the turn that just ran weighed, for the next cold load of *this*
        thread.

        A failed measurement is ignored rather than stored as absence: the previous good
        figure still describes this thread's configuration better than nothing does. Like
        the compaction override, this deliberately does not bump ``updated_at`` — it is
        bookkeeping about a turn, not activity of its own."""
        if overhead is None:
            return

        def work(session: Session) -> None:
            conversation = session.get(Conversation, conversation_id)
            if conversation is not None:
                conversation.context_overhead = overhead.as_dict()

        await in_session(self._engine, work)


def _family(session: Session, conversation_id: str) -> list[Conversation]:
    """The thread's spawn family: its root and everything below it. A thread whose parent is
    gone heads its own family, so it can still be filed. Empty when the thread is gone."""
    links = dict(session.exec(select(Conversation.id, Conversation.parent_id)).all())
    tree = ThreadTree.from_links(links)
    root = tree.root_of(conversation_id)
    if root not in links:
        return []
    family = [thread for thread in links if thread == root or tree.is_above(root, thread)]
    return list(session.exec(select(Conversation).where(col(Conversation.id).in_(family))).all())
