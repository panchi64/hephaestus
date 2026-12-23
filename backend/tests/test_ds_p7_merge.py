"""Two streams read as one: neither starves the other, and all close together."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

import pytest

from core.merge import merge


async def _busy(closed: list[str]) -> AsyncGenerator[str]:
    try:
        while True:
            yield "busy"
            await asyncio.sleep(0)
    finally:
        closed.append("busy")


async def _items(*items: str, closed: list[str], then_wait: bool = True) -> AsyncGenerator[str]:
    try:
        for item in items:
            yield item
        if then_wait:
            _ = await asyncio.Event().wait()
    finally:
        closed.append("items")


async def test_a_busy_source_does_not_hold_up_a_quiet_one():
    closed: list[str] = []
    merged = merge(_busy(closed), _items("a", "b", closed=closed))
    got = [await anext(merged) for _ in range(12)]
    await merged.aclose()
    assert [item for item in got if item != "busy"] == ["a", "b"]
    assert sorted(closed) == ["busy", "items"]


async def test_the_end_of_one_source_ends_and_closes_them_all():
    closed: list[str] = []
    merged = merge(_items(closed=closed), _items("only", closed=closed, then_wait=False))
    async with asyncio.timeout(1):
        assert [item async for item in merged] == ["only"]
    assert closed == ["items", "items"]


async def test_a_cancelled_reader_closes_every_source():
    closed: list[str] = []
    merged = merge(_items(closed=closed), _items(closed=closed))
    waiting = asyncio.ensure_future(anext(merged))
    await asyncio.sleep(0.01)
    _ = waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        _ = await waiting
    assert closed == ["items", "items"]


async def test_a_source_that_fails_fails_the_merge():
    closed: list[str] = []

    async def broken() -> AsyncGenerator[str]:
        yield "one"
        raise RuntimeError("broken")

    merged = merge(broken(), _items(closed=closed))
    assert await anext(merged) == "one"
    with pytest.raises(RuntimeError, match="broken"):
        _ = await anext(merged)
    assert closed == ["items"]
