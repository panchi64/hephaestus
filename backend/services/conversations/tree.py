"""The in-memory message tree: nodes, parent/child links, version sets and the walks over them."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field

from pydantic_ai import ModelMessage, ModelResponse

from models._fields import new_id

from .sealed import SealedMessage


@dataclass
class Node:
    """One message in the tree: a serialized-on-write ``ModelMessage`` plus the
    structural metadata that orders and links it."""

    id: str
    parent_id: str | None
    seq: int
    #: The message, or its stored form until :attr:`message` is first read.
    body: ModelMessage | SealedMessage
    pinned: bool = False
    # Upload ids the operator attached to this turn (a user request). Held alongside the
    # message so the conversation detail can render attachment chips without re-reading the
    # row; the message blob itself carries only the marker, never the file content.
    attachment_ids: list[str] = field(default_factory=list)
    # Set on an assistant turn's first response node when the run that produced it
    # ended blocked — the human-readable reason. None otherwise.
    blocked_reason: str | None = None
    # What this response cost in wall-clock (see `models.conversation.Message`). Held on
    # the node so a warm thread reports the same totals as a cold one — the in-memory
    # tree is authoritative until the drainer catches up, so timings that lived only in
    # the queued row would vanish from the readout for the rest of the session.
    llm_ms: int | None = None
    ttft_ms: int | None = None
    tool_ms: int | None = None
    # A conversation-compaction checkpoint (see `record_compaction`): this node's message
    # is a summary, written by the thread's own model, of everything on the path up to and including
    # `compacted_through`. The summarized nodes stay in the tree untouched — only what the
    # *model* replays changes (`model_history`).
    compacted: bool = False
    compacted_through: str | None = None

    @property
    def message(self) -> ModelMessage:
        """The message, opened on the first read and kept. A read that can't open it raises
        and leaves it sealed."""
        if isinstance(self.body, SealedMessage):
            self.body = self.body.open()
        return self.body

    @message.setter
    def message(self, value: ModelMessage) -> None:
        self.body = value


@dataclass
class Redo:
    """A regenerate or an edit that has recorded no answer yet, and where the thread stood
    before it. Held only in memory: every way a turn ends settles it, and the stored leaf
    stays where it was until then (:attr:`Tree.stored_leaf_id`)."""

    #: The turn being redone: the answer regenerated, or the prompt edited.
    turn_id: str
    leaf_id: str | None
    #: The edited prompt once it is written down, None until then. Unused by a regenerate.
    prompt_id: str | None = None
    edit: bool = False


class Tree:
    """A conversation's message tree, held in memory while warm. Children lists are
    kept in ``seq`` (creation) order, which is the version order siblings render in."""

    def __init__(self) -> None:
        self.redo: Redo | None = None
        self.nodes: dict[str, Node] = {}
        # parent_id -> child ids, seq-ascending. Roots sit under the None key.
        self.children: dict[str | None, list[str]] = {}
        self.active_leaf_id: str | None = None
        self.next_seq: int = 0

    def add(self, node: Node) -> None:
        """Attach a node. Callers add in ascending ``seq`` (append assigns the next
        seq; rehydration feeds rows pre-sorted), so child lists stay seq-ordered."""
        self.nodes[node.id] = node
        self.children.setdefault(node.parent_id, []).append(node.id)
        self.next_seq = max(self.next_seq, node.seq + 1)

    def fallback_leaf(self, *, without: Collection[str] = ()) -> str | None:
        """The most-recently-created node not in ``without``, used when the active leaf is
        missing or dangling."""
        kept = (node for node in self.nodes.values() if node.id not in without)
        newest = max(kept, key=lambda n: n.seq, default=None)
        return newest.id if newest is not None else None

    @property
    def stored_leaf_id(self) -> str | None:
        """The leaf to write down. While a turn is being redone it is the one from before,
        so a crash leaves the previous answer open."""
        return self.active_leaf_id if self.redo is None else self.redo.leaf_id

    def active_path(self) -> list[Node]:
        """The nodes from root to the active leaf, in order."""
        return self.path_to(self.active_leaf_id)

    def path_to(self, leaf_id: str | None) -> list[Node]:
        """The nodes from root to ``leaf_id``, in order."""
        path: list[Node] = []
        cur = leaf_id
        seen: set[str] = set()
        while cur is not None and cur not in seen:
            node = self.nodes.get(cur)
            if node is None:
                break
            seen.add(cur)
            path.append(node)
            cur = node.parent_id
        path.reverse()
        return path

    def answered_before_redo(self) -> bool:
        """Whether the turn being redone had an answer where the thread stood."""
        if self.redo is None:
            return False
        cur = self.redo.leaf_id
        while cur is not None and (node := self.nodes.get(cur)) is not None:
            if isinstance(node.message, ModelResponse):
                return True
            if cur == self.redo.turn_id:
                return False
            cur = node.parent_id
        return False

    def append_chain(self, messages: list[ModelMessage]) -> list[Node]:
        """Add ``messages`` as a chain hanging off the current active leaf, and
        advance the leaf to the chain's tip. New nodes branch automatically when
        the leaf already has children (a regenerate/edit having moved it back)."""
        added: list[Node] = []
        parent = self.active_leaf_id
        for message in messages:
            node = Node(id=new_id(), parent_id=parent, seq=self.next_seq, body=message)
            self.add(node)
            parent = node.id
            added.append(node)
        if added:
            self.active_leaf_id = added[-1].id
        return added

    def _version_parent(self, node_id: str) -> str | None:
        """The node whose children hold ``node_id``'s version set — its parent, walked
        up through any compaction checkpoints.

        A checkpoint is **transparent** in version sets. Folding while a regenerate has
        the leaf reseated appends the checkpoint under that leaf and hangs the incoming
        answer off the checkpoint, so the raw parent of the new answer is bookkeeping,
        not the turn it is a version of."""
        node = self.nodes.get(node_id)
        parent = node.parent_id if node is not None else None
        seen: set[str] = set()
        while parent is not None and parent not in seen:
            candidate = self.nodes.get(parent)
            if candidate is None or not candidate.compacted:
                break
            seen.add(parent)
            parent = candidate.parent_id
        return parent

    def siblings(self, node_id: str) -> list[str]:
        """The version set ``node_id`` belongs to, in version (seq) order, including
        ``node_id`` itself — its :meth:`_version_parent`'s children with every checkpoint
        replaced by the real nodes beneath it.

        A checkpoint has no version set of its own: it is one thread's bookkeeping, not
        an alternative the operator can cycle to."""
        node = self.nodes.get(node_id)
        if node is None or node.compacted:
            return []
        return self._version_nodes(self.children.get(self._version_parent(node_id), []))

    def turn_versions(self, redo: Redo) -> list[str]:
        """Every version of the turn ``redo`` is for: its prompts, and each one's answers."""
        prompt = redo.turn_id if redo.edit else self._version_parent(redo.turn_id)
        prompts = self.siblings(prompt) if prompt is not None else []
        answers = [self._version_nodes(self.children.get(each, [])) for each in prompts]
        return [*prompts, *(answer for versions in answers for answer in versions)]

    def _version_nodes(self, ids: list[str]) -> list[str]:
        """``ids`` with each compaction checkpoint replaced by its own children (applied
        recursively), sorted into seq order — the order versions render in."""
        out: list[str] = []
        stack = list(reversed(ids))
        seen: set[str] = set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            node = self.nodes.get(cur)
            if node is None:
                continue
            if node.compacted:
                stack.extend(reversed(self.children.get(cur, [])))
            else:
                out.append(cur)
        out.sort(key=lambda i: self.nodes[i].seq)
        return out

    def stranded_checkpoints(self, start_id: str | None, doomed: set[str]) -> list[str]:
        """The checkpoints above ``start_id`` that ``doomed`` would leave carrying nothing.

        A checkpoint whose last real descendant is being deleted is bookkeeping for a
        branch that no longer exists — nothing replays through it any more, and leaving it
        behind would strand the active leaf on a divider whose turn is gone."""
        out: list[str] = []
        cur = start_id
        seen: set[str] = set()
        while cur is not None and cur not in seen:
            seen.add(cur)
            node = self.nodes.get(cur)
            if node is None or not node.compacted:
                break
            survivors = set(self.children.get(cur, [])) - doomed - set(out)
            if survivors:
                break
            out.append(cur)
            cur = node.parent_id
        return out

    def descend_to_leaf(self, node_id: str) -> str:
        """Follow the most recent child at each step down to a leaf — the tip a
        branch resumes at when its version is selected. Descending *through* a
        checkpoint is what makes a folded branch selectable: the version set names the
        answer under the checkpoint, and resuming it must land below the fold, not
        above it."""
        cur = node_id
        seen: set[str] = set()
        while cur not in seen:
            seen.add(cur)
            kids = self.children.get(cur, [])
            if not kids:
                return cur
            cur = max(kids, key=lambda cid: self.nodes[cid].seq)
        return cur

    def subtree_ids(self, node_id: str) -> list[str]:
        """``node_id`` and all its descendants, highest seq first (children before
        parents — a safe delete order under self-referential foreign keys)."""
        out: list[str] = []
        stack = [node_id]
        while stack:
            cur = stack.pop()
            if cur in self.nodes and cur not in out:
                out.append(cur)
                stack.extend(self.children.get(cur, []))
        out.sort(key=lambda i: self.nodes[i].seq, reverse=True)
        return out

    def remove(self, ids: list[str]) -> None:
        """Drop the given nodes from the tree, detaching them from their parents."""
        doomed = set(ids)
        for node_id in ids:
            node = self.nodes.get(node_id)
            if node is not None and node.parent_id in self.children:
                self.children[node.parent_id] = [
                    c for c in self.children[node.parent_id] if c != node_id
                ]
            _ = self.nodes.pop(node_id, None)
            _ = self.children.pop(node_id, None)
        # Tidy any now-empty child buckets we left behind.
        for parent_id in list(self.children):
            if parent_id in doomed:
                _ = self.children.pop(parent_id, None)
