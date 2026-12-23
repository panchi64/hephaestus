"""A lock per key: one holder at a time, and no entry for a key nobody is using."""

from __future__ import annotations

import asyncio
import gc

from core.keyed_locks import KeyedLocks


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_one_key_admits_one_holder_and_another_key_is_not_held_up():
    locks: KeyedLocks[str] = KeyedLocks()
    order: list[str] = []
    release = asyncio.Event()

    async def work(key: str, name: str, wait: bool) -> None:
        async with locks.holding(key):
            order.append(name)
            if wait:
                _ = await release.wait()

    first = asyncio.create_task(work("a", "first", True))
    await _settle()
    second = asyncio.create_task(work("a", "second", False))
    other = asyncio.create_task(work("b", "other", False))
    await _settle()

    assert order == ["first", "other"]
    assert locks.locked("a") and not locks.locked("b")

    release.set()
    _ = await asyncio.gather(first, second, other)
    assert order == ["first", "other", "second"]


async def test_a_key_is_kept_only_while_it_is_held_or_waited_for():
    locks: KeyedLocks[str] = KeyedLocks()
    release = asyncio.Event()

    async def work() -> None:
        async with locks.holding("a"):
            _ = await release.wait()

    holder = asyncio.create_task(work())
    waiter = asyncio.create_task(work())
    await _settle()
    assert len(locks) == 1

    release.set()
    _ = await asyncio.gather(holder, waiter)
    del holder, waiter
    _ = gc.collect()

    assert len(locks) == 0
    assert not locks.locked("a")


async def test_a_holder_that_fails_frees_the_key():
    locks: KeyedLocks[str] = KeyedLocks()

    async def fail() -> None:
        async with locks.holding("a"):
            raise RuntimeError("boom")

    results = await asyncio.gather(fail(), return_exceptions=True)
    assert isinstance(results[0], RuntimeError)

    async with asyncio.timeout(1):
        async with locks.holding("a"):
            assert locks.locked("a")
