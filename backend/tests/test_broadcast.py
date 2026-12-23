"""Fan-out: each subscriber gets the backlog then what follows, and a slow one is let go."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable

import pytest

from core.broadcast import Broadcast


async def _until(predicate: Callable[[], bool]) -> None:
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(0.005)


async def _collect(source: AsyncIterator[int], into: list[int]) -> None:
    async for item in source:
        into.append(item)


async def test_a_subscriber_gets_the_backlog_and_then_each_item_once():
    feed: Broadcast[int] = Broadcast()
    kept: list[int] = [1, 2]
    got: list[int] = []
    reader = asyncio.create_task(_collect(feed.subscribe(lambda: list(kept)), got))
    await _until(lambda: got == [1, 2])

    for item in (3, 4):
        kept.append(item)
        feed.publish(item)
    await _until(lambda: len(got) == 4)
    feed.close()
    await reader

    assert got == [1, 2, 3, 4]
    assert feed.subscriber_count == 0


async def test_every_subscriber_hears_each_item():
    feed: Broadcast[int] = Broadcast()
    first: list[int] = []
    second: list[int] = []
    readers = [asyncio.create_task(_collect(feed.subscribe(), into)) for into in (first, second)]
    await _until(lambda: feed.subscriber_count == 2)

    feed.publish(7)
    await _until(lambda: first == second == [7])
    feed.close()
    _ = await asyncio.gather(*readers)

    assert first == second == [7]


async def test_a_subscriber_that_falls_too_far_behind_is_dropped_and_the_rest_go_on():
    feed: Broadcast[int] = Broadcast(queue_max=3)
    slow = feed.subscribe(lambda: [0])
    assert await anext(slow) == 0
    fast: list[int] = []
    reader = asyncio.create_task(_collect(feed.subscribe(), fast))
    await _until(lambda: feed.subscriber_count == 2)

    for item in range(1, 6):  # the slow one never reads, the fast one reads each
        feed.publish(item)
        await _until(lambda want=item: len(fast) == want)

    assert fast == [1, 2, 3, 4, 5]
    assert feed.subscriber_count == 1
    assert [item async for item in slow] == []

    feed.close()
    await reader


async def test_a_closed_feed_replays_its_backlog_and_stops():
    feed: Broadcast[int] = Broadcast()
    feed.close()

    assert [item async for item in feed.subscribe(lambda: [1, 2])] == [1, 2]
    assert feed.closed


async def test_a_subscription_whose_backlog_fails_leaves_nothing_attached():
    feed: Broadcast[int] = Broadcast()
    seen: list[str] = []

    def broken() -> list[int]:
        raise RuntimeError("boom")

    source = feed.subscribe(
        broken, on_attach=lambda: seen.append("in"), on_detach=lambda: seen.append("out")
    )
    with pytest.raises(RuntimeError, match="boom"):
        _ = await anext(source)

    assert feed.subscriber_count == 0
    assert seen == ["in", "out"]


async def test_none_is_an_item_like_any_other():
    feed: Broadcast[int | None] = Broadcast()
    source = feed.subscribe(lambda: [None])
    assert await anext(source) is None

    feed.publish(None)
    feed.publish(1)

    assert await anext(source) is None
    assert await anext(source) == 1
    await source.aclose()


async def test_disconnecting_ends_the_subscriptions_there_are_and_takes_new_ones():
    feed: Broadcast[int] = Broadcast()
    old = feed.subscribe(lambda: [0])
    assert await anext(old) == 0
    feed.publish(1)

    feed.disconnect()

    assert [item async for item in old] == []
    assert not feed.closed
    new = feed.subscribe()
    pending = asyncio.ensure_future(anext(new))
    await _until(lambda: feed.subscriber_count == 1)
    feed.publish(2)
    assert await pending == 2
    await new.aclose()


async def test_disconnecting_cuts_a_backlog_replay_short():
    feed: Broadcast[int] = Broadcast()
    source = feed.subscribe(lambda: [1, 2, 3])
    assert await anext(source) == 1

    feed.disconnect()

    assert [item async for item in source] == []
    assert feed.subscriber_count == 0


async def test_disconnecting_holds_back_an_item_already_on_its_way_to_a_reader():
    feed: Broadcast[int] = Broadcast()
    got: list[int] = []
    reader = asyncio.create_task(_collect(feed.subscribe(), got))
    await _until(lambda: feed.subscriber_count == 1)

    feed.publish(1)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    feed.disconnect()
    await reader

    assert got == []


async def test_closing_lets_a_backlog_replay_finish():
    feed: Broadcast[int] = Broadcast()
    source = feed.subscribe(lambda: [1, 2, 3])
    assert await anext(source) == 1

    feed.close()

    assert [item async for item in source] == [2, 3]


async def test_the_hooks_bracket_a_subscription():
    feed: Broadcast[int] = Broadcast()
    seen: list[str] = []
    source = feed.subscribe(
        lambda: [1], on_attach=lambda: seen.append("in"), on_detach=lambda: seen.append("out")
    )

    assert await anext(source) == 1
    assert seen == ["in"]
    feed.close()
    assert [item async for item in source] == []

    assert seen == ["in", "out"]
