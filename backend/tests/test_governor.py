"""What the governor settles on, against simulated servers under realistic agent work."""

from __future__ import annotations

from typing import override

import pytest

from runs import Endpoint
from runs.governor import TICK_S, Governor, OpenRequest
from tests._model_server_sim import FakeClock, ServerSpec, Simulation

SEEDS = 20
HOURS_2 = 7200.0


def _to_three(n: int) -> float:
    """Gains up to three at once, then nothing more."""
    return {1: 1.0, 2: 1.7, 3: 2.3}.get(n, 2.35)


def _scales(n: int) -> float:
    return 0.05 + 0.95 * min(n, 16)


async def _runs(spec: ServerSpec, seeds: int = SEEDS) -> list[Simulation]:
    runs = [Simulation(seed, spec) for seed in range(seeds)]
    for run in runs:
        await run.run(HOURS_2)
    return runs


@pytest.mark.parametrize(
    ("spec", "level"),
    [
        (ServerSpec(lambda _n: 1.0, agents=4, serial=True), 1),
        (ServerSpec(lambda _n: 1.0, agents=4), 1),
        (ServerSpec(_to_three, agents=6), 3),
        (ServerSpec(_to_three, agents=6, reports_cache=False), 3),
        (ServerSpec(lambda n: 1.0 if n == 1 else 0.15, agents=4), 1),
        (ServerSpec(lambda n: {1: 1.0, 2: 1.7}.get(n, 0.3), agents=5), 2),
        (ServerSpec(float, agents=8, personal=False, refuse_at=6), 5),
    ],
    ids=["serial", "shares", "gains-to-3", "no-cache-report", "collapses", "to-2", "hosted-429"],
)
async def test_a_server_settles_at_what_it_can_take(spec: ServerSpec, level: int):
    settled = [run.usual_level() for run in await _runs(spec)]
    assert settled.count(level) >= 0.95 * SEEDS, settled


async def test_a_server_that_scales_is_opened_up_as_far_as_demand_goes():
    for run in await _runs(ServerSpec(_scales, agents=16), seeds=6):
        assert (run.usual_level() or 0) >= 10


async def test_a_server_that_halts_in_company_is_rarely_given_any():
    for run in await _runs(ServerSpec(lambda n: 1.0 if n == 1 else 0.02, agents=4), seeds=10):
        crowded = sum((level or 0) > 1 for level in run.levels) / len(run.levels)
        assert crowded < 0.03
        assert run.most_open == 2


async def test_the_slots_a_server_reports_are_never_exceeded():
    for run in await _runs(ServerSpec(_scales, agents=8, slots=2), seeds=4):
        assert run.most_open == 2


async def test_a_hosted_server_is_not_cut_again_and_again():
    for run in await _runs(ServerSpec(float, agents=8, personal=False, refuse_at=6), seeds=6):
        assert run.refused < 30
        assert min(level for level in run.levels if level is not None) >= 3


class _NoLines:
    def snapshot(self, key: str) -> tuple[int, int]:
        del key
        return 0, 0

    def settle(self, key: str) -> None:
        del key


def _governor() -> tuple[Governor, FakeClock]:
    clock = FakeClock()
    governor = Governor(clock=clock.clock, wall=clock.wall)
    governor.attach(_NoLines())
    return governor, clock


HOSTED = Endpoint(id="cloud", name="cloud", model="m")
LOCAL = Endpoint(id="local", name="local", model="m", personal=True)


def test_a_personal_server_starts_at_one_and_a_hosted_one_open():
    governor, _ = _governor()
    assert (governor.level(LOCAL), governor.level(HOSTED)) == (1, None)


def test_a_failure_with_nothing_else_open_changes_nothing():
    governor, _ = _governor()
    governor.sent(HOSTED, context_tokens=100, before_tokens=0).overloaded("HTTP 429")
    assert governor.level(HOSTED) is None


def test_failures_close_together_are_one_cut():
    governor, clock = _governor()
    open_requests = [governor.sent(HOSTED, context_tokens=1, before_tokens=0) for _ in range(8)]
    for request in open_requests[:3]:
        request.overloaded("HTTP 429")
        clock.now += 1
    assert governor.level(HOSTED) == 4


def test_a_request_ends_only_once():
    governor, _ = _governor()
    first = governor.sent(HOSTED, context_tokens=1, before_tokens=0)
    _ = governor.sent(HOSTED, context_tokens=1, before_tokens=0)
    first.discarded()
    first.overloaded("HTTP 429")
    assert governor.level(HOSTED) is None


def _stream(governor: Governor, *, context_tokens: int, endpoint: Endpoint = HOSTED) -> OpenRequest:
    """A streamed request that has said nothing yet."""
    request = governor.sent(endpoint, context_tokens=context_tokens, before_tokens=0)
    request.probe = lambda: 0
    return request


async def _learn_speeds(governor: Governor, clock: FakeClock, endpoint: Endpoint) -> None:
    for _ in range(5):
        request = governor.sent(endpoint, context_tokens=2000, before_tokens=0)
        clock.now += 4
        request.output()
        clock.now += 10
        request.finished(context=2000, cached=0, written=300, first_s=4)
        await governor.tick()


class _Eager(_NoLines):
    """Work always waiting for another place."""

    @override
    def snapshot(self, key: str) -> tuple[int, int]:
        return 1, 5


async def _trying_two() -> tuple[Governor, FakeClock]:
    governor, clock = _governor()
    governor.attach(_Eager())
    for _ in range(3):
        await _learn_speeds(governor, clock, LOCAL)
    assert governor.level(LOCAL) == 2
    return governor, clock


async def test_two_prompts_that_get_no_answer_end_the_trial():
    governor, clock = await _trying_two()
    for _ in range(2):
        _ = _stream(governor, context_tokens=2000, endpoint=LOCAL)
    for _ in range(15):
        clock.now += TICK_S
        await governor.tick()
    assert governor.level(LOCAL) == 1


async def test_a_long_prompt_is_given_the_time_it_needs():
    governor, clock = await _trying_two()
    for _ in range(2):
        _ = _stream(governor, context_tokens=60_000, endpoint=LOCAL)
    for _ in range(50):
        clock.now += TICK_S
        await governor.tick()
    assert governor.level(LOCAL) == 2


async def test_a_kept_level_drops_when_the_server_stops_answering():
    stalled = False

    def throughput(n: int) -> float:
        return 0.0 if stalled else _to_three(n)

    run = Simulation(1, ServerSpec(throughput, agents=6))
    await run.run(HOURS_2)
    assert run.usual_level() == 3
    while run.open < 3 or run.governor.level(run.endpoint) != 3:
        await run.run(1)
    stalled = True
    await run.run(300)
    assert run.governor.level(run.endpoint) == 1


async def test_a_hosted_model_that_thinks_in_silence_is_not_overloaded():
    governor, clock = _governor()
    await _learn_speeds(governor, clock, HOSTED)
    quiet = [_stream(governor, context_tokens=2000) for _ in range(4)]
    quiet[0].output()
    for _ in range(150):
        clock.now += TICK_S
        await governor.tick()
    assert governor.level(HOSTED) is None


async def test_a_hosted_server_forgets_its_cuts_once_it_is_open_again():
    governor, clock = _governor()

    def dropped_together() -> None:
        first, second = (governor.sent(HOSTED, context_tokens=1, before_tokens=0) for _ in range(2))
        first.overloaded("a dropped connection")
        second.discarded()

    async def until_open() -> float:
        since = clock.now
        while governor.level(HOSTED) is not None:
            await _learn_speeds(governor, clock, HOSTED)
        return clock.now - since

    waits: list[float] = []
    for _ in range(4):
        dropped_together()
        waits.append(await until_open())
        clock.now += 86_400
    assert max(waits) < min(waits) * 1.5


@pytest.mark.parametrize("reports", [True, False], ids=["reported", "silent"])
async def test_losing_the_prompt_cache_is_not_taken_for_overload(reports: bool):
    good = ServerSpec(_to_three, agents=6, evicts=True, reports_cache=reports)
    settled = [run.usual_level() or 0 for run in await _runs(good)]
    assert sum(level >= 3 for level in settled) >= 0.7 * SEEDS, settled

    bad = ServerSpec(lambda n: 1.0 if n == 1 else 0.15, 4, evicts=True, reports_cache=reports)
    crowded: list[float] = []
    for run in await _runs(bad):
        assert run.usual_level() == 1
        crowded.append(sum((level or 0) > 1 for level in run.levels) / len(run.levels))
    # A cold prompt of 40,000 tokens takes minutes to read honestly, so a trial does too.
    assert sum(crowded) / len(crowded) < 0.1


async def test_a_response_that_is_not_streamed_may_take_its_time():
    governor, clock = _governor()
    await _learn_speeds(governor, clock, HOSTED)
    for _ in range(2):
        _ = governor.sent(HOSTED, context_tokens=2000, before_tokens=0)
    for _ in range(200):
        clock.now += TICK_S
        await governor.tick()
    assert governor.level(HOSTED) is None


