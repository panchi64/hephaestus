"""How many turns each delegation tree has taken without the operator, and who waits on them.

Private (the underscore keeps manifest discovery from taking it for a feature). In memory on
purpose: a rail against a runaway loop, not a fact.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field

#: How many trees with no thread waiting are remembered.
_IDLE_TREES_KEPT = 64


@dataclass
class TreeBudget:
    """One tree's consecutive unattended turns, and its ``(owner, thread)`` pairs left
    waiting for the operator."""

    limit: int
    spent: int = 0
    #: How many times the operator has given the budget back.
    resets: int = 0
    waiting: set[tuple[str, str]] = field(default_factory=set)

    def spend(self) -> bool:
        """Count one turn, unless the budget is used up."""
        if self.spent >= self.limit:
            return False
        self.spent += 1
        return True

    def refund(self, resets: int) -> None:
        """Uncount a turn spent when the budget had been given back ``resets`` times. One
        spent before a later reset is already uncounted."""
        if resets == self.resets:
            self.spent = max(0, self.spent - 1)

    def reset(self) -> None:
        self.spent = 0
        self.resets += 1

    def release(self) -> set[tuple[str, str]]:
        """Take the threads left waiting."""
        released, self.waiting = self.waiting, set()
        return released


class TreeBudgets:
    """Every tree's :class:`TreeBudget`, by root thread."""

    def __init__(self, limit: int) -> None:
        self._limit: int = limit
        self._trees: dict[str, TreeBudget] = {}

    def spent(self, root: str) -> int:
        tree = self._trees.get(root)
        return tree.spent if tree is not None else 0

    def spend(self, root: str) -> bool:
        """Count one unattended turn of this tree; False when its budget is used up."""
        return self._touch(root).spend()

    def resets(self, root: str) -> int:
        """What to hand :meth:`refund` for a turn spent now."""
        tree = self._trees.get(root)
        return tree.resets if tree is not None else 0

    def refund(self, root: str, resets: int) -> None:
        """Uncount a turn that never started."""
        tree = self._trees.get(root)
        if tree is not None:
            tree.refund(resets)

    def exhaust(self, root: str) -> None:
        self._touch(root).spent = self._limit

    def reset(self, root: str) -> None:
        """Give the tree its whole budget back. Its waiting threads stay until released."""
        tree = self._trees.get(root)
        if tree is not None:
            tree.reset()

    def wait(self, root: str, owner_id: str, conversation_id: str) -> bool:
        """Leave a thread waiting for the operator; True when it is its tree's first."""
        waiting = self._touch(root).waiting
        first = not waiting
        waiting.add((owner_id, conversation_id))
        return first

    def release(self, root: str) -> set[tuple[str, str]]:
        """Take the threads this tree left waiting, for the caller to dispatch."""
        tree = self._trees.get(root)
        return tree.release() if tree is not None else set()

    def is_waiting(self, conversation_id: str) -> bool:
        return any(
            conversation_id == thread for tree in self._trees.values() for _, thread in tree.waiting
        )

    def forget(self, thread_ids: Collection[str]) -> None:
        """Drop the trees rooted at these threads, and the threads from every other tree."""
        for root in thread_ids:
            _ = self._trees.pop(root, None)
        for tree in self._trees.values():
            tree.waiting = {entry for entry in tree.waiting if entry[1] not in thread_ids}

    def _touch(self, root: str) -> TreeBudget:
        """This tree's budget, made the newest. Only idle trees make room for it: dropping one
        with threads waiting would strand their deliveries."""
        tree = self._trees.pop(root, None) or TreeBudget(self._limit)
        self._trees[root] = tree
        idle = [key for key, each in self._trees.items() if not each.waiting and key != root]
        for key in idle[: max(0, len(idle) + 1 - _IDLE_TREES_KEPT)]:
            del self._trees[key]
        return tree
