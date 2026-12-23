"""What a reader takes from one path through a thread: the transcript, the replay, the timings,
the rendered turns and the listing's row."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

from pydantic_ai import ModelMessage

from runs.timings import TimingTotals
from services.conversation_view import MessageView, project_tree

from .paths import ReplayHistory, active_path_model, replay_boundary, replay_nodes, view_nodes
from .projection import project
from .tree import Node, Tree


class PathTip(NamedTuple):
    """What the listing shows of a path: its newest text and the model it last ran on."""

    preview: str | None
    model: str | None


def path_tip(path: list[Node]) -> PathTip:
    """The path's tip, opening the messages it is read from.

    Called for a leaf before the thread moves to it: a message that can't be opened then
    fails the move, and never the listing or a write made after it."""
    # A checkpoint is the tip right after a fold, and its summary is no preview.
    turns = [node for node in path if not node.compacted]
    texts = (project(node.message)[1] for node in reversed(turns))
    return PathTip(next((text for text in texts if text), None), active_path_model(turns))


@dataclass(frozen=True)
class ThreadPath:
    """A thread's active path, walked once for every view a read takes of it."""

    tree: Tree
    nodes: list[Node]

    def messages(self) -> list[ModelMessage]:
        return [node.message for node in self.nodes]

    def replay(self) -> ReplayHistory:
        replayed = [node.message for node in replay_nodes(self.nodes)]
        return ReplayHistory(replayed, replay_boundary(self.nodes))

    def timings(self) -> TimingTotals:
        ttft = [n.ttft_ms for n in self.nodes if n.ttft_ms is not None]
        return TimingTotals(
            llm_ms=sum(n.llm_ms or 0 for n in self.nodes),
            tool_ms=sum(n.tool_ms or 0 for n in self.nodes),
            ttft_ms_total=sum(ttft),
            ttft_samples=len(ttft),
        )

    def views(self) -> list[MessageView]:
        nodes = view_nodes(self.nodes)
        compacted_ids = frozenset(n.id for n in nodes if n.compacted)
        views = project_tree([(n.id, n.message) for n in nodes], compacted_ids=compacted_ids)
        for view in views:
            node = self.tree.nodes.get(view.id)
            if node is not None:
                view.pinned = node.pinned
                view.attachment_ids = node.attachment_ids
                view.blocked_reason = node.blocked_reason
            siblings = self.tree.siblings(view.id)
            if siblings:
                view.version_count = len(siblings)
                view.version_index = siblings.index(view.id) if view.id in siblings else 0
        return views
