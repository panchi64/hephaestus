"""Per-host request spacing (`core.throttle.DomainThrottle`)."""

from __future__ import annotations

import asyncio

import pytest

from core.throttle import DomainThrottle


async def test_throttle_spaces_same_host():
    throttle = DomainThrottle(min_interval_s=0.05)
    start = asyncio.get_event_loop().time()
    async with throttle.slot("https://x.com/a"):
        pass
    async with throttle.slot("https://x.com/b"):
        pass
    assert asyncio.get_event_loop().time() - start >= 0.05  # second waited out the gap


async def test_throttle_does_not_block_distinct_hosts():
    throttle = DomainThrottle(min_interval_s=10.0)
    start = asyncio.get_event_loop().time()
    async with throttle.slot("https://a.com/"):
        pass
    async with throttle.slot("https://b.com/"):  # different host → no wait
        pass
    assert asyncio.get_event_loop().time() - start < 1.0


async def test_throttle_disabled_is_noop():
    async with DomainThrottle(min_interval_s=0.0).slot("https://a.com/"):
        pass  # never waits, never raises


async def test_throttle_prune_keeps_a_locked_host(monkeypatch: pytest.MonkeyPatch):
    # At the tracking cap, pruning must skip a host whose lock is held — else two same-host
    # requests would acquire different locks and run in parallel.
    monkeypatch.setattr("core.throttle._MAX_TRACKED", 1)
    throttle = DomainThrottle(min_interval_s=0.01)
    release = asyncio.Event()

    async def hold_a() -> None:
        async with throttle.slot("https://a.com/"):
            _ = await release.wait()

    task = asyncio.create_task(hold_a())
    await asyncio.sleep(0.05)  # let it acquire a.com's slot
    async with throttle.slot("https://b.com/"):  # at cap ⇒ triggers a prune
        pass
    assert throttle.tracks("a.com")  # locked host survived the prune
    release.set()
    await task


async def test_cancelled_waiter_leaves_the_queue():
    throttle = DomainThrottle(min_interval_s=0.01)
    release = asyncio.Event()

    async def hold() -> None:
        async with throttle.slot("https://x.com/"):
            _ = await release.wait()

    async def wait_in_line() -> None:
        async with throttle.slot("https://x.com/"):
            pass

    holder = asyncio.create_task(hold())
    await asyncio.sleep(0.02)
    waiter = asyncio.create_task(wait_in_line())
    await asyncio.sleep(0.02)
    _ = waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    release.set()
    await holder
    async with asyncio.timeout(1.0):  # the next caller is not stuck behind the cancelled one
        async with throttle.slot("https://x.com/"):
            pass


async def test_wait_s_bounds_the_queue_and_the_gap_and_frees_the_slot():
    throttle = DomainThrottle(min_interval_s=0.3)
    async with throttle.slot("https://x.com/"):
        pass
    # The lock is free, but the gap since the last request outlasts the deadline.
    with pytest.raises(TimeoutError):
        async with throttle.slot("https://x.com/", wait_s=0.05):
            pytest.fail("ran inside the gap")
    async with asyncio.timeout(1.0):  # the timed-out caller released the lock
        async with throttle.slot("https://x.com/"):
            pass
