"""A bounded mapping: what it drops for room, and what counts as a use."""

from __future__ import annotations

import pytest

from core.bounded import BoundedDict


def test_the_oldest_written_entry_goes_first():
    held: BoundedDict[str, int] = BoundedDict(2)
    held["a"], held["b"], held["c"] = 1, 2, 3

    assert list(held.items()) == [("b", 2), ("c", 3)]


def test_writing_a_key_again_makes_it_the_newest():
    held: BoundedDict[str, int] = BoundedDict(2)
    held["a"], held["b"] = 1, 2
    held["a"] = 10
    held["c"] = 3

    assert list(held) == ["a", "c"]


def test_a_read_keeps_an_entry_only_when_asked_to():
    plain: BoundedDict[str, int] = BoundedDict(2)
    used: BoundedDict[str, int] = BoundedDict(2, refresh_on_read=True)
    for held in (plain, used):
        held["a"], held["b"] = 1, 2
        assert held["a"] == 1
        assert held.get("a") == 1
        held["c"] = 3

    assert list(plain) == ["b", "c"]
    assert list(used) == ["a", "c"]


def test_peeking_and_asking_whether_a_key_is_held_are_not_uses():
    held: BoundedDict[str, int] = BoundedDict(2, refresh_on_read=True)
    held["a"], held["b"] = 1, 2

    assert held.peek("a") == 1
    assert "a" in held
    assert held.peek("missing", 0) == 0
    held["c"] = 3

    assert list(held) == ["b", "c"]


def test_only_what_is_dropped_for_room_is_reported():
    dropped: list[tuple[str, int]] = []
    held: BoundedDict[str, int] = BoundedDict(1, on_evict=lambda k, v: dropped.append((k, v)))
    held["a"] = 1
    del held["a"]
    held["b"] = 2
    held["c"] = 3
    assert held.pop("c") == 3

    assert dropped == [("b", 2)]
    assert len(held) == 0


def test_walking_the_entries_is_not_a_use_of_them():
    held: BoundedDict[str, int] = BoundedDict(3, refresh_on_read=True)
    held["a"], held["b"], held["c"] = 1, 2, 3

    assert list(held.items()) == [("a", 1), ("b", 2), ("c", 3)]
    assert list(held.values()) == [1, 2, 3]
    assert 2 in held.values()
    assert held == {"a": 1, "b": 2, "c": 3}
    assert list(held) == ["a", "b", "c"]


def test_replacing_a_value_keeps_its_place_and_works_while_iterating():
    held: BoundedDict[str, int] = BoundedDict(2)
    held["a"], held["b"] = 1, 2

    for key, value in held.items():
        held.replace(key, value * 10)
    held["c"] = 3

    assert list(held.items()) == [("b", 20), ("c", 3)]
    with pytest.raises(KeyError):
        held.replace("missing", 0)


def test_a_mapping_that_could_hold_nothing_is_refused():
    with pytest.raises(ValueError, match="at least 1"):
        _ = BoundedDict[str, int](0)
