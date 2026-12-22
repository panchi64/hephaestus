"""A mapping that forgets its oldest entries once it is full."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, ItemsView, Iterator, MutableMapping, ValuesView
from typing import overload, override


class BoundedDict[K, V](MutableMapping[K, V]):
    """Holds at most ``maxsize`` entries, dropping the least recently written.

    A write always makes its key the newest. A read does too when ``refresh_on_read`` is
    set, which turns least-recently-written into least-recently-used. ``on_evict`` hears of
    each entry dropped for room, never of one the caller removed, and must not write back
    to the mapping. Writing while iterating raises, as reordering a dict does;
    :meth:`replace` is the write that keeps the order.
    """

    def __init__(
        self,
        maxsize: int,
        *,
        refresh_on_read: bool = False,
        on_evict: Callable[[K, V], None] | None = None,
    ) -> None:
        if maxsize < 1:
            raise ValueError("maxsize must be at least 1")
        self._maxsize: int = maxsize
        self._refresh_on_read: bool = refresh_on_read
        self._on_evict: Callable[[K, V], None] | None = on_evict
        self._items: OrderedDict[K, V] = OrderedDict()

    @property
    def maxsize(self) -> int:
        return self._maxsize

    @override
    def __getitem__(self, key: K) -> V:
        value = self._items[key]
        if self._refresh_on_read:
            self._items.move_to_end(key)
        return value

    @override
    def __setitem__(self, key: K, value: V) -> None:
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self._maxsize:
            old_key, old_value = self._items.popitem(last=False)
            if self._on_evict is not None:
                self._on_evict(old_key, old_value)

    @override
    def __delitem__(self, key: K) -> None:
        del self._items[key]

    @override
    def __iter__(self) -> Iterator[K]:
        return iter(self._items)

    @override
    def __len__(self) -> int:
        return len(self._items)

    @override
    def __contains__(self, key: object) -> bool:
        return key in self._items

    @override
    def items(self) -> ItemsView[K, V]:
        return self._items.items()

    @override
    def values(self) -> ValuesView[V]:
        return self._items.values()

    def replace(self, key: K, value: V) -> None:
        """Change the value of a key that is held, leaving how recent it counts as.

        Raises:
            KeyError: ``key`` is not held.
        """
        if key not in self._items:
            raise KeyError(key)
        self._items[key] = value

    @overload
    def peek(self, key: K) -> V | None: ...
    @overload
    def peek[D](self, key: K, default: D) -> V | D: ...
    def peek[D](self, key: K, default: D | None = None) -> V | D | None:
        """The value for ``key`` without counting as a use of it."""
        return self._items.get(key, default)
