"""A snapshot step that fails leaves what it was for in place to be tried again."""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast

import pytest

from services.home.checkpoints import (
    CheckpointError,
    Checkpoints,
    PrivateStores,
    Turn,
    TurnChange,
)

TURN = Turn("conv-1", "prompt-1")


def _folder(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    root.mkdir()
    _ = (root / "a.txt").write_text("one\n")
    return root


def _fail_once(monkeypatch: pytest.MonkeyPatch, method: str) -> None:
    """Make the next call of a ``Checkpoints`` method fail."""
    real = cast(Callable[..., Awaitable[object]], getattr(Checkpoints, method))
    failed: list[bool] = []

    async def flaky(*args: object) -> object:
        if not failed:
            failed.append(True)
            raise CheckpointError("boom")
        return await real(*args)

    monkeypatch.setattr(Checkpoints, method, flaky)


async def test_a_reader_that_fails_to_take_after_leaves_it_to_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = _folder(tmp_path, "app")
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("run-1", TURN, "p", root)
    _ = (root / "a.txt").write_text("two\n")
    store.mark_ended("run-1")
    _fail_once(monkeypatch, "_snapshot")
    with pytest.raises(CheckpointError):
        _ = await store.changes(TURN, "p", root)

    await store.finish("run-1")

    assert await store.changes(TURN, "p", root) == [TurnChange("a.txt", "modified")]


async def test_a_finish_that_fails_drops_that_one_and_takes_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    first, second = _folder(tmp_path, "first"), _folder(tmp_path, "second")
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("run-1", TURN, "p1", first)
    await store.begin("run-1", TURN, "p2", second)
    _ = (first / "a.txt").write_text("two\n")
    _ = (second / "a.txt").write_text("two\n")
    _fail_once(monkeypatch, "_snapshot")

    with pytest.raises(CheckpointError):
        await store.finish("run-1")

    # Either mount may be the one that failed: the entries are a set.
    found = [await store.changes(TURN, key, root) for key, root in (("p1", first), ("p2", second))]
    assert sorted(found, key=len) == [[], [TurnChange("a.txt", "modified")]]
    lost = ("p1", first) if not found[0] else ("p2", second)
    report = await store.put_back(TURN, *lost)
    assert report.skipped == [("*", "this turn has no snapshot of how it left these files")]
    assert (lost[1] / "a.txt").read_text() == "two\n"


async def test_a_held_forget_that_fails_is_still_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    volume = tmp_path / "private"
    (volume / "checkpoints" / "p.git").mkdir(parents=True)
    store = Checkpoints(tmp_path / "checkpoints", private=PrivateStores(volume, volume / "s"))
    forgotten: list[str] = []
    fail: list[bool] = [True]

    async def forget_in(_self: Checkpoints, _store: Path, conversation_id: str) -> None:
        if conversation_id == "held" and fail:
            _ = fail.pop()
            raise CheckpointError("boom")
        forgotten.append(conversation_id)

    monkeypatch.setattr(Checkpoints, "_forget_in", forget_in)
    await store.forget("held")

    def mounted(_path: object) -> bool:
        return True

    monkeypatch.setattr(os.path, "ismount", mounted)
    with pytest.raises(CheckpointError):
        await store.forget("other")
    forgotten.clear()
    await store.forget("third")

    assert "held" in forgotten
