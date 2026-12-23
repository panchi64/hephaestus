"""The thread list's change signal: coalescing, its two audiences, and slow subscribers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import pytest

from services.conversations import ListedChange
from services.thread_list_signal import ThreadListSignal

WINDOW_S = 0.1
ORDINARY, PRIVATE, UNKNOWN = "ordinary", "private", "unknown"


@dataclass
class Heard:
    """What a caller who sees the Private area was told, and one who doesn't."""

    seeing: list[int] = field(default_factory=list)
    locked_out: list[int] = field(default_factory=list)


def _signal(*, queue_max: int = 64) -> ThreadListSignal:
    signal = ThreadListSignal(coalesce_s=WINDOW_S, queue_max=queue_max)
    signal.file((ORDINARY,), False)
    signal.file((PRIVATE,), True)
    return signal


@asynccontextmanager
async def _listening(signal: ThreadListSignal) -> AsyncGenerator[Heard]:
    """Every tick to each audience after the first, as they arrive."""
    heard = Heard()

    async def read(stream: AsyncGenerator[int], into: list[int]) -> None:
        async for version in stream:
            into.append(version)

    tasks: list[asyncio.Task[None]] = []
    for sees_private, into in ((True, heard.seeing), (False, heard.locked_out)):
        stream = signal.subscribe(lambda sees=sees_private: sees)
        _ = await anext(stream)
        tasks.append(asyncio.create_task(read(stream, into)))
    try:
        yield heard
    finally:
        signal.stop()
        _ = await asyncio.gather(*tasks)


async def _version(signal: ThreadListSignal, *, sees_private: bool) -> int:
    stream = signal.subscribe(lambda: sees_private)
    try:
        return await anext(stream)
    finally:
        await stream.aclose()


async def test_a_burst_makes_one_prompt_tick_and_one_trailing_one():
    signal = _signal()
    async with _listening(signal) as heard:
        for _ in range(20):
            signal.touch((ORDINARY,))
        await asyncio.sleep(0.01)
        assert len(heard.seeing) == 1
        await asyncio.sleep(WINDOW_S * 3)

        for versions in (heard.seeing, heard.locked_out):
            assert len(versions) == 2 and versions[0] < versions[1]


async def test_one_touch_makes_one_tick():
    signal = _signal()
    async with _listening(signal) as heard:
        signal.touch((ORDINARY,))
        await asyncio.sleep(WINDOW_S * 2)
        assert len(heard.seeing) == len(heard.locked_out) == 1


async def test_versions_increase_while_the_clock_stands_still(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("services.thread_list_signal._now_ms", lambda: 1000)
    signal = _signal()
    async with _listening(signal) as heard:
        for _ in range(3):
            signal.touch((ORDINARY,))
            signal.touch((ORDINARY,))
            await asyncio.sleep(WINDOW_S * 2.5)
        assert len(heard.locked_out) == 6
        assert heard.locked_out == sorted(set(heard.locked_out))


async def test_a_private_touch_neither_reaches_nor_delays_the_ordinary_audience():
    signal = _signal()
    async with _listening(signal) as heard:
        signal.touch((PRIVATE,))
        await asyncio.sleep(0.01)
        assert (len(heard.seeing), len(heard.locked_out)) == (1, 0)

        signal.touch((ORDINARY,))
        await asyncio.sleep(0.01)
        assert (len(heard.seeing), len(heard.locked_out)) == (1, 1)

        await asyncio.sleep(WINDOW_S * 2)
        assert (len(heard.seeing), len(heard.locked_out)) == (2, 1)


async def test_a_hidden_tick_leaves_the_ordinary_version_alone():
    signal = _signal()
    before = await _version(signal, sees_private=False)
    await asyncio.sleep(0.005)
    signal.touch((PRIVATE,))
    assert await _version(signal, sees_private=False) == before
    assert await _version(signal, sees_private=True) > before
    signal.stop()


async def test_a_thread_not_known_to_be_ordinary_is_taken_for_private():
    signal = _signal()
    async with _listening(signal) as heard:
        signal.touch((UNKNOWN,))
        signal.touch(())
        await asyncio.sleep(WINDOW_S * 2)
        assert heard.locked_out == []
        assert heard.seeing


@pytest.mark.parametrize("private", [True, False])
async def test_a_deleted_thread_is_announced_by_the_side_it_was_on(private: bool):
    signal = _signal()
    threads = frozenset(("t",))
    signal.conversation_changed(ListedChange(threads, "created", private=private))
    await asyncio.sleep(WINDOW_S * 1.5)
    async with _listening(signal) as heard:
        signal.conversation_changed(ListedChange(threads, "deleted"))
        await asyncio.sleep(WINDOW_S * 1.5)
        assert len(heard.locked_out) == (0 if private else 1)
        signal.touch(threads)
        await asyncio.sleep(WINDOW_S * 1.5)
        assert len(heard.locked_out) == (0 if private else 1)


async def test_a_caller_whose_view_changes_is_told_once_and_moved():
    signal = _signal()
    sees = True
    stream = signal.subscribe(lambda: sees)
    _ = await anext(stream)

    for flipped in (False, True):
        sees = flipped
        signal.recheck_visibility()
        async with asyncio.timeout(1):
            assert await anext(stream) == await _version(signal, sees_private=flipped)
        assert signal.subscriber_count == 1

        waiting = asyncio.ensure_future(anext(stream))
        signal.recheck_visibility()
        await asyncio.sleep(0.01)
        assert not waiting.done()
        signal.touch((PRIVATE,))
        await asyncio.sleep(0.01)
        assert waiting.done() == flipped
        signal.touch((ORDINARY,))
        async with asyncio.timeout(1):
            _ = await waiting
        await asyncio.sleep(WINDOW_S * 2.5)
        if flipped:
            # The ordinary touch fell in the private one's window, so its own tick trails.
            _ = await anext(stream)
    signal.stop()
    assert [version async for version in stream] == []


async def test_a_slow_subscriber_is_dropped_and_never_blocks_a_touch():
    signal = _signal(queue_max=2)
    slow = signal.subscribe(lambda: True)
    _ = await anext(slow)
    for _ in range(3):
        signal.touch((ORDINARY,))
        await asyncio.sleep(WINDOW_S * 1.5)
    assert signal.subscriber_count == 0
    assert [version async for version in slow] == []
    signal.stop()


async def test_private_activity_never_drops_a_stalled_ordinary_subscriber():
    signal = _signal(queue_max=2)
    stalled = signal.subscribe(lambda: False)
    first = await anext(stalled)
    for _ in range(5):
        signal.touch((PRIVATE,))
        await asyncio.sleep(WINDOW_S * 1.2)
    assert signal.subscriber_count == 1

    signal.touch((ORDINARY,))
    async with asyncio.timeout(1):
        assert await anext(stalled) > first
    signal.stop()


@pytest.mark.parametrize("sees_private", [True, False])
@pytest.mark.parametrize("end", [ThreadListSignal.stop, ThreadListSignal.disconnect])
async def test_stopping_and_disconnecting_end_a_subscription(
    end: Callable[[ThreadListSignal], None], sees_private: bool
):
    signal = _signal()
    stream = signal.subscribe(lambda: sees_private)
    _ = await anext(stream)
    end(signal)
    async with asyncio.timeout(1):
        assert [version async for version in stream] == []
    signal.stop()


async def test_a_stopped_signal_publishes_nothing_more():
    signal = _signal()
    async with _listening(signal) as heard:
        signal.touch((ORDINARY,))
        signal.touch((ORDINARY,))
        await asyncio.sleep(0.01)
        signal.stop()
        signal.touch((ORDINARY,))
        signal.touch_everyone()
        await asyncio.sleep(WINDOW_S * 2)
        assert (len(heard.seeing), len(heard.locked_out)) == (1, 1)
