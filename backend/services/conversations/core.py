"""The store's shared state and residency: the tree cache, the per-conversation rehydrate, the
owner memo, the write-behind queue, and the thread lifecycle (create, delete).
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from collections.abc import Callable
from typing import TYPE_CHECKING

from sqlalchemy import Engine, delete
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from core.bounded import BoundedDict
from core.callbacks import Callbacks
from core.db import in_session, read_blocking
from core.keyed_locks import KeyedLocks
from core.vault import Vault, VaultLocked
from core.worker import WriteBehindWorker
from models.approval_grant import ApprovalGrant
from models.conversation import Conversation, Message
from models.thread_worktree import ThreadWorktree
from services.embeddings import Embedder
from services.permissions import DEFAULT_PERMISSION, permission_level
from services.sealing import open_sealed

from .reading import path_tip
from .records import ConversationBinding, ConversationSummaryView, ListedChange, ModelChoice
from .rows import EmbedJob, HydratedRow, PersistJob, defer_fk
from .sealed import SealedMessage
from .tree import Node, Tree
from .usage import forget_priced

# How many conversation trees stay decrypted in memory; a miss costs one rehydrate.
_DEFAULT_MAX_CACHED_CONVERSATIONS = 64

# Owner memo rows kept per cached tree; a row is two short strings, so the memo can far
# outlive the trees.
_OWNER_MEMO_MULTIPLE = 8


class ConversationUnavailableError(RuntimeError):
    """A thread's stored rows could not be read, so nothing can be recorded into it."""

    def __init__(self, conversation_id: str) -> None:
        super().__init__(f"conversation {conversation_id} could not be loaded")
        self.conversation_id: str = conversation_id


def _load_rows(
    session: Session, conversation_id: str
) -> tuple[list[HydratedRow], str | None] | None:
    """A thread's rows and its active leaf, or None when there is no such thread."""
    conversation = session.get(Conversation, conversation_id)
    if conversation is None:
        return None
    rows = session.exec(
        select(Message).where(Message.conversation_id == conversation_id).order_by(col(Message.seq))
    ).all()
    return [
        HydratedRow(
            id=r.id,
            parent_id=r.parent_id,
            seq=r.seq,
            pinned=r.pinned,
            blob=r.blob,
            attachment_ids=r.attachment_ids,
            blocked_reason=r.blocked_reason,
            compacted=r.compacted,
            compacted_through=r.compacted_through,
            llm_ms=r.llm_ms,
            ttft_ms=r.ttft_ms,
            tool_ms=r.tool_ms,
        )
        for r in rows
    ], conversation.active_leaf_id


class StoreCore:
    if TYPE_CHECKING:
        # Implemented by sibling mixins; declared here so mixins can call across.
        async def _persist(self, _job: PersistJob, /) -> None: ...
        def _on_drop(self, _job: PersistJob, _exc: Exception, /) -> None: ...
        async def _embed_stored(self, _job: EmbedJob, /) -> None: ...
        def _open_work_summary(self, _conversation: Conversation, /) -> str | None: ...
        async def get_summary(
            self, _conversation_id: str, _owner_id: str, /
        ) -> ConversationSummaryView | None: ...
        async def binding(self, _conversation_id: str, /) -> ConversationBinding: ...

    def __init__(
        self,
        engine: Engine,
        vault: Vault,
        embedder: Embedder | None = None,
        *,
        max_cached_conversations: int = _DEFAULT_MAX_CACHED_CONVERSATIONS,
    ) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault
        #: Called with a conversation and its new level whenever the level is set. These and the
        #: two below reraise: a listener that failed left something open or unfiled.
        self._level_listeners: Callbacks[str, str] = Callbacks(
            "conversations: a new permission level", reraise=True
        )
        # Embeds each persisted turn for cross-chat semantic search. Best-effort: without
        # one, messages persist without a vector and recall falls back to keyword.
        self._embedder: Embedder | None = embedder
        # Least-recently-used first. Each entry holds the messages read so far decrypted,
        # inline image bytes included, so the cache is bounded; eviction costs one rehydrate.
        self._cache: OrderedDict[str, Tree] = OrderedDict()
        self._max_cached: int = max_cached_conversations
        # Conversations with durable work still queued. `record()` extends the cached
        # tree in place and hands the drainer a slice, so evicting in between would make
        # the next `record` rehydrate rows that lack the slice. Never evicted; the count
        # drains as writes land.
        self._pending: Counter[str] = Counter()
        # Conversations a parked run will be written into when it ends.
        self._pinned: set[str] = set()
        # conversation id -> owner. Immutable, so memoized off the write-behind path, and
        # bounded because the drainer touches every conversation ever persisted.
        self._owners: BoundedDict[str, str] = BoundedDict(
            max_cached_conversations * _OWNER_MEMO_MULTIPLE, refresh_on_read=True
        )
        self._locks: KeyedLocks[str] = KeyedLocks()
        self._privacy_listeners: Callbacks[set[str], bool] = Callbacks(
            "conversations: threads filed in or out of the Private area", reraise=True
        )
        self._attached_listeners: Callbacks[str, set[str]] = Callbacks(
            "conversations: uploads attached", reraise=True
        )
        self._listed_listeners: Callbacks[ListedChange] = Callbacks(
            "conversations: the thread list changed"
        )
        # Private threads deleted by this process, and their owners. What still names one in
        # memory (a run's events, a queued notice) must not read as an ordinary thread's.
        self._deleted_private: dict[str, str] = {}
        self._worker: WriteBehindWorker[PersistJob] = WriteBehindWorker(
            self._persist,
            name="persistence-drainer",
            unlocked=vault.unlocked_event,
            on_drop=self._on_drop,
        )
        # Apart from the writes, so a model server that hangs holds up no turn.
        self._vectors: WriteBehindWorker[EmbedJob] = WriteBehindWorker(
            self._embed_stored, name="message-embedder", unlocked=vault.unlocked_event
        )

    async def start(self) -> None:
        await self._worker.start()
        await self._vectors.start()

    def on_privacy(self, listener: Callable[[set[str], bool], None]) -> None:
        """Call ``listener`` with the threads filed in (True) or out of the Private area,
        and with each thread that starts out private."""
        self._privacy_listeners.add(listener)

    def refile(self, conversation_ids: set[str], private: bool) -> None:
        """Tell the privacy listeners which side these threads are on, as their rows already
        say. For rows written around the store, as a restored backup's are."""
        if conversation_ids:
            self._moved(conversation_ids, private)

    def _privacy_changed(self, conversation_ids: set[str], private: bool) -> None:
        self._privacy_listeners.fire(conversation_ids, private)

    def _moved(self, conversation_ids: set[str], private: bool) -> None:
        # Announced on each side of the move: whoever sees only one side lost or gained rows.
        change = ListedChange(frozenset(conversation_ids))
        self._listed_listeners.fire(change)
        try:
            self._privacy_changed(conversation_ids, private)
        finally:
            self._listed_listeners.fire(change)

    def on_listed(self, listener: Callable[[ListedChange], None]) -> None:
        """Call ``listener`` whenever something the listing shows of a thread changed, once a
        listing would show it."""
        self._listed_listeners.add(listener)

    def _listed(self, conversation_id: str) -> None:
        self._listed_listeners.fire(ListedChange(frozenset((conversation_id,))))

    def on_attached(self, listener: Callable[[str, set[str]], None]) -> None:
        """Call ``listener`` with a thread and the uploads its messages were just recorded
        with, whichever write recorded them. It runs inside that write, so it can't await."""
        self._attached_listeners.add(listener)

    async def stop(self) -> None:
        """Drain the queued writes and forget everything decrypted."""
        await self._worker.stop()
        await self._vectors.stop()
        self._cache.clear()
        self._deleted_private.clear()
        forget_priced()

    @property
    def engine(self) -> Engine:
        return self._engine

    @property
    def embedder(self) -> Embedder | None:
        """The embedder for message vectors; assignable when the endpoint changes."""
        return self._embedder

    @embedder.setter
    def embedder(self, value: Embedder | None) -> None:
        self._embedder = value

    @property
    def vault(self) -> Vault:
        """The vault that seals message payloads."""
        return self._vault

    async def flush(self) -> None:
        """Wait until every queued write is stored and embedded."""
        await self.written()
        await self._vectors.join()

    async def written(self) -> None:
        """Wait until every queued write is stored, whether or not it is embedded yet."""
        await self._worker.join()

    def evict_cache(self) -> None:
        """Drop the cached trees so the next read rehydrates from the database, except those
        with a write still queued or a redo under way."""
        for conversation_id, tree in list(self._cache.items()):
            if not (self._pending[conversation_id] or tree.redo):
                del self._cache[conversation_id]

    @property
    def cached_ids(self) -> list[str]:
        """Cached conversation ids, least recently used first."""
        return list(self._cache)

    def pending_writes(self, conversation_id: str) -> int:
        """How many queued durable writes still pin this conversation's tree."""
        return self._pending[conversation_id]

    @property
    def memoized_owner_ids(self) -> list[str]:
        """Conversation ids whose owner is memoized, least recently used first."""
        return list(self._owners)

    @property
    def deleted_private_ids(self) -> set[str]:
        """Private threads deleted since the store started."""
        return set(self._deleted_private)

    @property
    def max_memoized_owners(self) -> int:
        """The owner memo's ceiling."""
        return self._owners.maxsize

    # --- cache residency -----------------------------------------------------------
    def _cache_put(self, conversation_id: str, tree: Tree) -> Tree:
        """Install a tree as the most-recently-used entry and trim the others back to the cap:
        its caller is about to extend it, so it stays even when every other entry is held."""
        self._cache[conversation_id] = tree
        self._cache.move_to_end(conversation_id)
        self._trim_cache(keep=conversation_id)
        return tree

    def pin(self, conversation_id: str) -> None:
        """Keep the conversation's tree cached until :meth:`unpin`."""
        self._pinned.add(conversation_id)

    def unpin(self, conversation_id: str) -> None:
        self._pinned.discard(conversation_id)
        self._trim_cache()

    def cache_get(self, conversation_id: str) -> Tree | None:
        """The cached tree, counting the read as a use so it isn't evicted next.

        The listing summary and the compaction leaf check peek with ``self._cache.get``
        instead: the listing walks every conversation, and promoting each would flatten the
        ordering and could evict the thread in use.
        """
        tree = self._cache.get(conversation_id)
        if tree is not None:
            self._cache.move_to_end(conversation_id)
        return tree

    def _trim_cache(self, keep: str | None = None) -> None:
        """Drop least-recently-used trees until the cache is back within its cap.

        Entries with queued durable work, a parked run or a redo under way are skipped:
        evicting one mid-turn would make the next `record` rehydrate rows lacking the new
        slice or the moved leaf, and a parked run's finish should not need a blocking reload.
        If every entry is held the cache runs over the cap until they settle.
        """
        if len(self._cache) <= self._max_cached:
            return
        for conversation_id, tree in list(self._cache.items()):
            if len(self._cache) <= self._max_cached:
                break
            if conversation_id == keep or conversation_id in self._pinned:
                continue
            if self._pending[conversation_id] or tree.redo:
                continue
            # A held lock means a rehydrate is in flight; dropping it would let a second
            # one clobber the tree the first is about to install.
            if self._locks.locked(conversation_id):
                continue
            del self._cache[conversation_id]

    async def create_conversation(
        self,
        owner_id: str,
        title: str | None = None,
        ephemeral: bool = False,
        *,
        project_id: str | None = None,
        permission: str | None = None,
        agent_name: str | None = None,
        parent_id: str | None = None,
        workspace_key: str | None = None,
        private: bool = False,
        model_choice: ModelChoice | None = None,
    ) -> str:
        """Start a thread. ``project_id`` files it (null is unfiled, which is visible
        under every scope) and lets it write that project.

        ``permission`` is the level it *starts* at and moves freely afterwards; absent, the
        default level applies. ``agent_name`` is the agent it runs; absent, the default.
        ``parent_id``, ``workspace_key`` and ``model_choice`` are a spawned agent's: the
        thread that spawned it, the workspace every turn of it works in, and the model they
        run on. A child of a private thread is private whatever ``private`` says, so
        delegation can't carry its content out of the area."""

        def work(session: Session) -> tuple[str, bool]:
            parent = session.get(Conversation, parent_id) if parent_id is not None else None
            conversation = Conversation(
                private=private or (parent is not None and parent.private),
                owner_id=owner_id,
                title_enc=self._seal_title(title),
                ephemeral=ephemeral,
                message_count=0,
                project_id=project_id,
                agent_name=agent_name,
                parent_id=parent_id,
                workspace_key=workspace_key or None,
                model_role=model_choice.role if model_choice is not None else None,
                model_endpoint_id=model_choice.endpoint_id if model_choice is not None else None,
                model_name=model_choice.model if model_choice is not None else None,
                permission_level=(
                    DEFAULT_PERMISSION if permission is None else permission_level(permission)
                ),
            )
            session.add(conversation)
            session.flush()
            return conversation.id, conversation.private

        conversation_id, is_private = await in_session(self._engine, work)
        _ = self._cache_put(conversation_id, Tree())
        self._owners[conversation_id] = owner_id
        if is_private:
            self._privacy_changed({conversation_id}, True)
        self._listed_listeners.fire(
            ListedChange(frozenset((conversation_id,)), "created", private=is_private)
        )
        return conversation_id

    async def exists(self, conversation_id: str, owner_id: str) -> bool:
        """Whether ``conversation_id`` names a conversation owned by ``owner_id``."""

        def work(session: Session) -> bool:
            conversation = session.get(Conversation, conversation_id)
            return conversation is not None and conversation.owner_id == owner_id

        return await in_session(self._engine, work)

    async def tree(self, conversation_id: str) -> Tree:
        """The conversation's tree, from the cache or rehydrated once from the DB. A thread that
        isn't there reads as empty and is not cached: a backup import may bring it back."""
        cached = self.cache_get(conversation_id)
        if cached is not None:
            return cached

        # Per-conversation lock with a re-check, so a stale DB snapshot cannot clobber a
        # concurrent record()/history().
        async with self._locks.holding(conversation_id):
            cached = self.cache_get(conversation_id)
            if cached is not None:
                return cached

            loaded = await in_session(
                self._engine, lambda session: _load_rows(session, conversation_id)
            )
            # A write recorded while the read was in flight owns the cache entry.
            cached = self._cache.get(conversation_id)
            if cached is not None:
                return cached
            if loaded is None:
                return Tree()
            return self._cache_put(conversation_id, self._build_tree(*loaded))

    def hydrate_blocking(self, conversation_id: str) -> Tree:
        """The conversation's tree read from the database on the calling thread and cached,
        for ``record()``, which cannot await. A thread with rows is never recorded into an
        empty tree, since its new nodes would reuse the sequence numbers of the stored ones.
        One that is gone gives an empty tree that is not cached, like :meth:`tree`.

        Raises :class:`ConversationUnavailableError` when the rows cannot be read or opened
        (a locked vault, a database that stays busy)."""
        try:
            loaded = read_blocking(
                self._engine, lambda session: _load_rows(session, conversation_id)
            )
            if loaded is None:
                return Tree()
            return self._cache_put(conversation_id, self._build_tree(*loaded))
        except (VaultLocked, OperationalError) as exc:
            raise ConversationUnavailableError(conversation_id) from exc

    def _build_tree(self, rows: list[HydratedRow], active: str | None) -> Tree:
        """The tree of these rows, its messages still sealed except at the active path's tip:
        a locked vault or an unreadable newest answer fails the load."""
        tree = Tree()
        for row in rows:  # pre-sorted by seq
            tree.add(
                Node(
                    id=row.id,
                    parent_id=row.parent_id,
                    seq=row.seq,
                    body=SealedMessage(row.blob, self._vault),
                    pinned=row.pinned,
                    attachment_ids=row.attachment_ids,
                    blocked_reason=row.blocked_reason,
                    compacted=row.compacted,
                    compacted_through=row.compacted_through,
                    llm_ms=row.llm_ms,
                    ttft_ms=row.ttft_ms,
                    tool_ms=row.tool_ms,
                )
            )
        tree.active_leaf_id = active if active in tree.nodes else tree.fallback_leaf()
        _ = path_tip(tree.active_path())
        return tree

    def _seal_title(self, title: str | None) -> str | None:
        """A title on its way to the DB. ``None`` stays ``None``, distinct from an empty title."""
        return None if title is None else self._vault.encrypt_str(title)

    def _open_title(self, conversation: Conversation) -> str | None:
        """A title on its way out: sealed, or the legacy cleartext of a row the startup
        backfill has not reached."""
        return open_sealed(self._vault, conversation.title_enc, conversation.title)

    async def delete_conversation(self, conversation_id: str) -> None:
        """Drop a conversation and its messages from the durable record, and evict
        the in-memory tree."""

        def owner_if_private(session: Session) -> str | None:
            conversation = session.get(Conversation, conversation_id)
            if conversation is None or not conversation.private:
                return None
            return conversation.owner_id

        # Noted before the row goes, so the thread never reads as ordinary in between.
        if (owner_id := await in_session(self._engine, owner_if_private)) is not None:
            self._deleted_private[conversation_id] = owner_id

        def work(session: Session) -> None:
            conversation = session.get(Conversation, conversation_id)
            # Defer FK checks so the whole message set drops in one statement,
            # without ordering children before parents for the self-referential FK.
            defer_fk(session)
            _ = session.exec(delete(Message).where(col(Message.conversation_id) == conversation_id))
            _ = session.exec(
                delete(ThreadWorktree).where(col(ThreadWorktree.conversation_id) == conversation_id)
            )
            _ = session.exec(
                delete(ApprovalGrant).where(col(ApprovalGrant.conversation_id) == conversation_id)
            )
            if conversation is not None:
                session.delete(conversation)

        # Under the rehydrate's lock, or one that read the rows before they went would cache
        # them afterwards.
        async with self._locks.holding(conversation_id):
            await in_session(self._engine, work)
            _ = self._cache.pop(conversation_id, None)
        _ = self._owners.pop(conversation_id, None)
        self._listed_listeners.fire(ListedChange(frozenset((conversation_id,)), "deleted"))

    async def owner_of(self, conversation_id: str) -> str | None:
        """The conversation's owner, memoized: it never changes and this is on the
        write-behind path."""
        cached = self._owners.get(conversation_id)
        if cached is not None:
            return cached

        def work(session: Session) -> str | None:
            conversation = session.get(Conversation, conversation_id)
            return conversation.owner_id if conversation is not None else None

        owner_id = await in_session(self._engine, work)
        if owner_id is not None:
            self._owners[conversation_id] = owner_id
        return owner_id

    def _submit(self, job: PersistJob) -> None:
        """Queue durable work and pin its conversation in the cache until it lands; until
        then the cached tree is the only place the turn's structure exists. A thread with no
        cached tree is gone (:meth:`hydrate_blocking`), so there is nothing to write."""
        job.tree = self._cache.get(job.conversation_id)
        if job.tree is None:
            return
        self._pending[job.conversation_id] += 1
        self._worker.submit(job)
        if job.moves_listing:
            self._listed(job.conversation_id)
        if attached := {uid for row in job.rows for uid in row.attachment_ids}:
            self._attached_listeners.fire(job.conversation_id, attached)

    def _move_leaf(self, conversation_id: str, leaf_id: str | None) -> None:
        """Queue an active-leaf move; the denormalized model rides along because the new
        path may have run on a different one. Called before the leaf moves in memory, so a
        branch that can't be opened (:func:`path_tip`) leaves the thread where it stood."""
        tree = self._cache.get(conversation_id)
        model = path_tip(tree.path_to(leaf_id)).model if tree is not None else None
        self._submit(
            PersistJob(
                kind="active_leaf",
                conversation_id=conversation_id,
                active_leaf_id=leaf_id,
                model=model,
            )
        )

    def _release(self, job: PersistJob) -> None:
        """Drop this job's pin once it has reached a terminal disposition."""
        conversation_id = job.conversation_id
        if self._pending[conversation_id] <= 1:
            del self._pending[conversation_id]  # keep the Counter from growing forever
        else:
            self._pending[conversation_id] -= 1
