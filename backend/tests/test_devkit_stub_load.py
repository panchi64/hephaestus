"""The stub's load mode: a server that slows down, as a real one does."""

from __future__ import annotations

import asyncio
import time

from devkit.stub.load import Load, LoadSpec, prompt_tokens


async def _timed(load: Load, requests: int, tokens: float) -> float:
    async def one() -> None:
        with load.request():
            await load.write(tokens)

    started = time.monotonic()
    _ = await asyncio.gather(*(one() for _ in range(requests)))
    return time.monotonic() - started


async def test_it_takes_no_time_until_it_is_given_a_speed():
    assert await _timed(Load(), 3, 10_000) < 0.2


async def test_it_keeps_its_speed_up_to_what_it_is_good_at_and_loses_it_beyond():
    load = Load()
    load.set(LoadSpec(tokens_per_s=100, good_at=2, beyond=0.5))
    alone, two, three = [await _timed(load, n, 20) for n in (1, 2, 3)]
    assert alone >= 0.19 and two < alone * 2
    # Two requests' worth of work, halved, shared by three: each at a third of its speed.
    assert three > alone * 1.8
    assert load.state()["most_open"] == 3
    assert load.open == 0


def test_a_prompt_cache_leaves_only_the_last_message_to_read():
    total, new = prompt_tokens([{"content": "a" * 400}, {"content": "b" * 40}])
    assert total > new > 0
    assert prompt_tokens(None) == (16, 16)
