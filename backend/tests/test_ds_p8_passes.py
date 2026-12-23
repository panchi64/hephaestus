"""What the two after-unlock passes wait on, and that an open workspace runs them in turn."""

from __future__ import annotations

import asyncio

import pytest

from harness import workspace_wiring
from runs import Run, RunRegistry, RunStream
from services.conversations.list_columns import PREVIEW_CHARS, clip_preview
from services.thread_list_backfill import ThreadListBackfill

from ._helpers import client_app

OWNER = "operator"


def _run(run_id: str) -> Run:
    return Run(id=run_id, kind="chat", owner_id=OWNER, stream=RunStream(), conversation_id="t")


def test_a_run_parked_on_the_operator_holds_no_background_work_back():
    runs = RunRegistry()
    parked = _run("parked")
    runs.register(parked)
    assert runs.working(OWNER)

    parked.park()

    assert runs.busy(OWNER) and not runs.working(OWNER)


def test_a_claim_and_a_live_run_both_count_as_working():
    runs = RunRegistry()
    assert not runs.working(OWNER)
    runs.claim("thread", OWNER)
    assert runs.working(OWNER)
    runs.release("thread", OWNER)
    runs.register(_run("live"))
    assert runs.working(OWNER) and not runs.working("someone else")


def test_clipping_a_preview_twice_changes_nothing():
    text = "x" * (PREVIEW_CHARS - 1) + " tail"
    once = clip_preview(text)
    assert once is not None and clip_preview(once) == once
    assert once == "x" * (PREVIEW_CHARS - 1)
    assert clip_preview("   ") is None


async def test_an_open_workspace_packs_vectors_once_the_list_fill_has_ended(
    monkeypatch: pytest.MonkeyPatch,
):
    order: list[str] = []
    real_run = ThreadListBackfill.run

    async def fill(self: ThreadListBackfill) -> None:
        await real_run(self)
        await asyncio.sleep(0.05)
        order.append("list fill")

    async def pack(*_args: object) -> int:
        order.append("vector packing")
        return 0

    monkeypatch.setattr(ThreadListBackfill, "run", fill)
    monkeypatch.setattr(workspace_wiring, "pack_legacy_vectors", pack)

    async with client_app():
        async with asyncio.timeout(5):
            while len(order) < 2:
                await asyncio.sleep(0.01)

    assert order == ["list fill", "vector packing"]
