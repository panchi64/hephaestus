"""This computer running short of memory or CPU, and what is held back when it does."""

from __future__ import annotations

import asyncio
import sys

import pytest

from core.host_load import HostReading, parse_pressure, parse_swap, read_mac
from runs import Endpoint, EndpointGate, Orchestrator, Run, RunRegistry, RunStatus
from runs.governor import TICK_S, Governor
from services.host_relief import HostRelief
from tests._model_server_sim import FakeClock

GB = 1024**3
STEADY = HostReading(memory="warning", swap_used=GB, load_per_core=0.5)
CRITICAL = HostReading(memory="critical", swap_used=GB, load_per_core=0.5)
HERE = Endpoint(
    id="a", name="a", model="big", server="http://localhost:1", personal=True, loopback=True
)
ALSO_HERE = Endpoint(
    id="b", name="b", model="small", server="http://localhost:2", personal=True, loopback=True
)
CLOUD = Endpoint(id="cloud", name="cloud", model="m")


class Host:
    """A governor on a fake clock whose computer reads as the test says."""

    def __init__(self) -> None:
        self.reading: HostReading = HostReading()
        self.time: FakeClock = FakeClock()
        self.governor: Governor = Governor(
            clock=self.time.clock, wall=self.time.wall, host=lambda: self.reading
        )

    async def for_seconds(self, seconds: float) -> None:
        for _ in range(int(seconds / TICK_S)):
            self.time.now += TICK_S
            await self.governor.tick()


async def test_a_steady_warning_is_not_strain():
    host = Host()
    host.reading = STEADY
    await host.for_seconds(600)
    assert host.governor.strain is None


async def test_a_warning_with_swap_growing_is_strain_until_it_has_been_calm():
    host = Host()
    for step in range(5):
        host.reading = HostReading("warning", GB + step * 40 * 1024**2, 0.5)
        await host.for_seconds(TICK_S)
    assert host.governor.strain == "memory"
    await host.for_seconds(14)
    assert host.governor.strain == "memory"
    await host.for_seconds(10)
    assert host.governor.strain is None


async def test_cpu_load_is_strain_only_once_it_lasts():
    host = Host()
    host.reading = HostReading("normal", 0, 2.0)
    await host.for_seconds(28)
    assert host.governor.strain is None
    await host.for_seconds(6)
    assert host.governor.strain == "cpu"


async def test_an_unknown_reading_never_holds_work_back():
    host = Host()
    await host.for_seconds(60)
    assert host.governor.strain is None


async def test_short_of_memory_servers_on_this_computer_take_turns():
    host = Host()
    governor = host.governor
    assert (governor.level(HERE), governor.level(ALSO_HERE)) == (1, 1)
    host.reading = CRITICAL
    await host.for_seconds(TICK_S)
    first = governor.sent(HERE, context_tokens=1, before_tokens=0)
    assert (governor.level(HERE), governor.level(ALSO_HERE)) == (1, 0)
    assert governor.level(CLOUD) is None
    first.discarded()
    assert governor.level(ALSO_HERE) == 1


async def test_a_request_waiting_on_the_other_server_goes_when_the_first_ends():
    host = Host()
    gate = EndpointGate(host.governor)
    host.reading = CRITICAL
    await host.for_seconds(TICK_S)
    order: list[str] = []

    async def ask(endpoint: Endpoint, done: asyncio.Event) -> None:
        async with gate.request(endpoint):
            request = host.governor.sent(endpoint, context_tokens=1, before_tokens=0)
            order.append(endpoint.id)
            _ = await done.wait()
            request.discarded()

    first, second = asyncio.Event(), asyncio.Event()
    a = asyncio.create_task(ask(HERE, first))
    await asyncio.sleep(0)
    b = asyncio.create_task(ask(ALSO_HERE, second))
    for _ in range(5):
        await asyncio.sleep(0)
    assert order == ["a"]
    first.set()
    second.set()
    async with asyncio.timeout(2):
        _ = await asyncio.gather(a, b)
    assert order == ["a", "b"]


def _holding(release: asyncio.Event) -> Orchestrator:
    async def orchestrator(_run: Run) -> None:
        _ = await release.wait()

    return orchestrator


async def _settle() -> None:
    for _ in range(8):
        await asyncio.sleep(0)


async def test_under_strain_unattended_runs_go_one_at_a_time_and_the_operator_is_not_held():
    host = Host()
    host.reading = CRITICAL
    await host.for_seconds(TICK_S)
    registry = RunRegistry(endpoints=EndpointGate(host.governor))
    release = asyncio.Event()
    children = [
        registry.submit(kind="linked", owner_id="o", orchestrator=_holding(release))
        for _ in range(3)
    ]
    chat = registry.submit(kind="chat", owner_id="o", orchestrator=_holding(release))
    await _settle()
    assert [run.status for run in children].count(RunStatus.running) == 1
    assert chat.status is RunStatus.running

    host.reading = HostReading("normal", GB, 0.1)
    await host.for_seconds(20)
    await _settle()
    assert [run.status for run in children].count(RunStatus.running) == 3
    release.set()
    for run in (*children, chat):
        await run.wait()


async def test_a_run_waiting_for_an_answer_does_not_hold_the_next_one_up_under_strain():
    host = Host()
    host.reading = CRITICAL
    await host.for_seconds(TICK_S)
    registry = RunRegistry(endpoints=EndpointGate(host.governor))

    async def asks(run: Run) -> None:
        run.park("needs an answer")

    release = asyncio.Event()
    parked = registry.submit(kind="linked", owner_id="o", orchestrator=asks)
    await _settle()
    assert parked.status is RunStatus.awaiting_input
    after = registry.submit(kind="linked", owner_id="o", orchestrator=_holding(release))
    await _settle()
    assert after.status is RunStatus.running
    # Answered: it waits its turn, then goes on.
    resumed = asyncio.Event()
    resumed.set()
    assert await registry.resume(parked.id, _holding(resumed)) is parked
    await _settle()
    assert parked.status is RunStatus.queued
    release.set()
    await after.wait()
    await parked.wait()
    assert parked.status is RunStatus.done


async def test_a_model_too_large_on_its_own_is_said_once():
    host = Host()
    told: list[str] = []

    async def notify(_title: str, body: str) -> None:
        told.append(body)

    relief = HostRelief(host.governor, None, notify)
    host.reading = CRITICAL
    _ = host.governor.sent(HERE, context_tokens=1, before_tokens=0)
    await host.for_seconds(50)
    await relief.step()
    assert told == []
    await host.for_seconds(20)
    await relief.step()
    await relief.step()
    assert len(told) == 1 and "big" in told[0]


async def test_memory_short_with_nothing_on_a_local_server_blames_no_model():
    host = Host()
    host.reading = CRITICAL
    _ = host.governor.sent(CLOUD, context_tokens=1, before_tokens=0)
    await host.for_seconds(300)
    assert host.governor.too_much_alone is None


def test_linux_pressure_reads_as_three_levels():
    def text(some: float, full: float) -> str:
        return (
            f"some avg10={some:.2f} avg60=0.00 avg300=0.00 total=1\n"
            f"full avg10={full:.2f} avg60=0.00 avg300=0.00 total=1\n"
        )

    assert parse_pressure(text(0, 0)) == "normal"
    assert parse_pressure(text(15, 2)) == "warning"
    assert parse_pressure(text(40, 20)) == "critical"
    assert parse_pressure("") is None


def test_linux_swap_in_use():
    text = "MemTotal: 100 kB\nSwapTotal:       2048 kB\nSwapFree:        1024 kB\n"
    assert parse_swap(text) == 1024 * 1024
    assert parse_swap("MemTotal: 100 kB\n") is None


@pytest.mark.skipif(sys.platform != "darwin", reason="reads the macOS kernel")
def test_the_mac_readings_are_there():
    reading = read_mac()
    assert reading.memory is not None
    assert reading.swap_used is not None and reading.swap_used >= 0
    assert reading.load_per_core is not None
