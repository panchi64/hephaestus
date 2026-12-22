"""A machine key's watch is kept while it can change an answer, and dropped after."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from services.vm.guest_writes import GuestWrites
from services.vm.spec import Bind

from .vm_support import watched


def _binds(root: Path) -> tuple[Bind, ...]:
    return (Bind(str(root), "/home/agent/session", False),)


def _keys(writes: GuestWrites) -> set[str]:
    return set(cast(dict[str, object], vars(writes)["_watches"]))


async def test_an_ended_machine_still_answers_for_its_window(tmp_path: Path):
    writes = GuestWrites()
    start = await writes.settle()
    _ = await watched(writes, "k", _binds(tmp_path))
    await writes.ending("k")
    writes.ended("k", deleted=True)
    end = await writes.settle()

    assert writes.wrote(tmp_path / "a", start, end, inode=0, replaced=True) is None


async def test_a_key_is_dropped_once_its_history_is_forgotten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("services.vm.guest_writes._HOST_CALLS_KEPT", 0)
    writes = GuestWrites()
    _ = await watched(writes, "k", _binds(tmp_path))
    await writes.ending("k")
    writes.ended("k", deleted=True)

    async with writes.host_call([]):
        pass

    assert _keys(writes) == set()


def test_ending_a_machine_that_was_never_watched_tracks_nothing():
    writes = GuestWrites()
    writes.ended("k", deleted=True)
    assert _keys(writes) == set()


async def test_an_escaped_machine_is_never_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("services.vm.guest_writes._HOST_CALLS_KEPT", 0)
    writes = GuestWrites()
    _ = await watched(writes, "k", _binds(tmp_path))
    await writes.ending("k")
    writes.ended("k", deleted=False)

    async with writes.host_call([]):
        pass

    assert _keys(writes) == {"k"}
