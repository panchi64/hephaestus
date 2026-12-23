"""Which thread spawned which, as a map built from rows already read.

Build one per operation and discard it: the rows change under any that is kept.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Self

from models.subagent import SubagentRecord


@dataclass(frozen=True)
class ThreadTree:
    """Threads by the thread above each. Every walk ends, even on rows that form a cycle."""

    parents: Mapping[str, str]

    @classmethod
    def from_links(cls, links: Mapping[str, str | None]) -> ThreadTree:
        """From every thread and its parent. One whose parent is not itself in ``links`` is
        the top of its tree."""
        return ThreadTree(
            {
                thread: parent
                for thread, parent in links.items()
                if parent is not None and parent in links
            }
        )

    def parent_of(self, thread: str) -> str | None:
        return self.parents.get(thread)

    def ancestors(self, thread: str) -> list[str]:
        """Every thread above this one, nearest first."""
        found: list[str] = []
        seen = {thread}
        parent = self.parent_of(thread)
        while parent is not None and parent not in seen:
            seen.add(parent)
            found.append(parent)
            parent = self.parent_of(parent)
        return found

    def is_above(self, upper: str, lower: str) -> bool:
        return upper in self.ancestors(lower)

    def root_of(self, thread: str) -> str:
        """The topmost thread above this one, or the thread itself."""
        return next(reversed(self.ancestors(thread)), thread)


@dataclass(frozen=True)
class DelegationTree(ThreadTree):
    """The spawned agents among some threads. The operator's thread at the top has no record,
    so it is in ``parents`` and ``children_of`` only as a parent."""

    #: Each agent's record, by its own thread.
    by_id: Mapping[str, SubagentRecord]
    #: The agents each thread spawned itself, in the order of the rows given.
    children_of: Mapping[str, Sequence[SubagentRecord]]

    @classmethod
    def from_rows(cls, rows: Iterable[SubagentRecord]) -> Self:
        by_id: dict[str, SubagentRecord] = {}
        children: dict[str, list[SubagentRecord]] = defaultdict(list)
        for row in rows:
            _ = by_id.setdefault(row.child_conversation_id, row)
            children[row.parent_conversation_id].append(row)
        return cls(
            parents={
                thread: row.parent_conversation_id
                for thread, row in by_id.items()
                if row.parent_conversation_id
            },
            by_id=by_id,
            children_of=dict(children),
        )

    def descendants(self, thread: str) -> list[SubagentRecord]:
        """Every agent below this thread, each followed by the agents below it."""
        found: list[SubagentRecord] = []
        seen: set[str] = set()
        pending = [*reversed(self.children_of.get(thread, ()))]
        while pending:
            row = pending.pop()
            if row.id in seen:
                continue
            seen.add(row.id)
            found.append(row)
            pending.extend(reversed(self.children_of.get(row.child_conversation_id, ())))
        return found

    def newest_below(self, thread: str) -> list[SubagentRecord]:
        """:meth:`descendants`, latest launch first."""
        return sorted(self.descendants(thread), key=lambda row: row.started_at, reverse=True)
