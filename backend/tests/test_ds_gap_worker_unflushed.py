"""A worker that stops with items unwritten reports each one, however it came to stop."""

from __future__ import annotations

import asyncio

from core.worker import Unflushed, WriteBehindWorker


async def test_items_cut_off_by_the_drain_deadline_are_reported():
    started = asyncio.Event()
    dropped: list[tuple[str, type[Exception]]] = []

    async def handler(_item: str) -> None:
        started.set()
        _ = await asyncio.Event().wait()

    worker = WriteBehindWorker(
        handler, name="test-drainer", on_drop=lambda item, exc: dropped.append((item, type(exc)))
    )
    await worker.start()
    worker.submit("in flight")
    worker.submit("queued")
    _ = await started.wait()

    await worker.stop(drain_timeout_s=0.05)

    assert sorted(dropped) == [("in flight", Unflushed), ("queued", Unflushed)]
    assert worker.pending == 0


async def test_items_parked_behind_a_locked_vault_are_reported_at_stop():
    locked = asyncio.Event()
    dropped: list[str] = []

    async def handler(_item: str) -> None:
        raise AssertionError("nothing is written while locked")

    worker = WriteBehindWorker(
        handler,
        name="test-drainer",
        unlocked=locked,
        on_drop=lambda item, _exc: dropped.append(item),
    )
    await worker.start()
    worker.submit("first")
    worker.submit("second")
    await asyncio.sleep(0)

    await worker.stop()

    assert sorted(dropped) == ["first", "second"]
    assert worker.pending == 0


async def test_a_drop_listener_that_fails_does_not_stop_the_worker_stopping():
    def refuse(_item: str, _exc: Exception) -> None:
        raise RuntimeError("no")

    async def handler(_item: str) -> None:
        _ = await asyncio.Event().wait()

    worker = WriteBehindWorker(handler, name="test-drainer", on_drop=refuse)
    await worker.start()
    worker.submit("one")
    worker.submit("two")
    await asyncio.sleep(0)

    await worker.stop(drain_timeout_s=0.05)

    assert worker.pending == 0
