"""The line under awkward timing: many requests from one run, cancellation at every point,
pauses that must free enough, and a randomized run of everything at once."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable

import pytest

from runs import Endpoint, EndpointGate, served_timeout, take_place_back
from runs import endpoint_line as line_module
from runs.governor import TICK_S
from tests.test_endpoint_places import Told
from tests.test_host_strain import ALSO_HERE, CRITICAL, HERE, Host

EP = Endpoint(id="ep", name="ep")


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(line_module, "ONE_OFF_PATIENCE_S", 0.002)
    monkeypatch.setattr(line_module, "IDLE_PATIENCE_S", 0.004)


async def _settle() -> None:
    for _ in range(12):
        await asyncio.sleep(0)


class _Server:
    """Counts what is on it at once."""

    def __init__(self, gate: EndpointGate) -> None:
        self.gate: EndpointGate = gate
        self.open: int = 0
        self.most: int = 0

    async def ask(self, endpoint: Endpoint, seconds: float = 0.002) -> None:
        async with self.gate.request(endpoint):
            request = self.gate.governor.sent(endpoint, context_tokens=1, before_tokens=0)
            self.open += 1
            self.most = max(self.most, self.open)
            try:
                await asyncio.sleep(seconds)
            finally:
                self.open -= 1
                request.discarded()


@pytest.mark.parametrize("level", [1, 3])
async def test_one_run_cannot_put_more_on_a_server_than_its_level(level: int):
    server = _Server(EndpointGate(Told(level)))
    async with server.gate.lease(EP, "chat"):
        _ = await asyncio.gather(*(server.ask(EP) for _ in range(8)))
    assert server.most == level
    assert server.gate.snapshot("ep") == (0, 0)


async def test_short_of_memory_two_turns_on_two_local_servers_ask_in_turn():
    host = Host()
    server = _Server(EndpointGate(host.governor))
    ready = asyncio.Barrier(3)

    async def turn(endpoint: Endpoint) -> None:
        async with server.gate.lease(endpoint, "chat"):
            _ = await ready.wait()
            _ = await ready.wait()
            for _ in range(4):
                await server.ask(endpoint)

    turns = [asyncio.create_task(turn(each)) for each in (HERE, ALSO_HERE)]
    _ = await ready.wait()
    host.reading = CRITICAL
    await host.for_seconds(TICK_S)
    _ = await ready.wait()
    async with asyncio.timeout(5):
        _ = await asyncio.gather(*turns)
    assert server.most == 1


@pytest.mark.usefixtures("quick")
async def test_a_cancelled_one_off_never_breaks_the_run_beside_it():
    gate = EndpointGate(Told(1))
    asked, done = asyncio.Event(), asyncio.Event()

    async def run() -> None:
        async with gate.lease(EP, "chat"):
            async with gate.request(EP):
                asked.set()
                _ = await done.wait()

    async def waits(kind: Callable[[], Awaitable[None]]) -> None:
        await kind()

    async def lease() -> None:
        async with gate.lease(EP, "chat"):
            pass

    async def one_off() -> None:
        async with gate.request(EP):
            pass

    holder = asyncio.create_task(run())
    _ = await asked.wait()
    behind = asyncio.create_task(waits(lease))
    await _settle()
    title = asyncio.create_task(waits(one_off))
    await asyncio.sleep(0.01)
    # In one step, so the run ends its request while the title is cancelled but still in line.
    done.set()
    _ = title.cancel()
    results = await asyncio.gather(holder, behind, title, return_exceptions=True)
    assert results[:2] == [None, None]
    assert gate.snapshot("ep") == (0, 0)


async def _pause_case(gate: EndpointGate, children: Endpoint, chat: Endpoint) -> bool:
    """Whether a chat behind two busy sub-agents starts once it asks for room."""
    started = asyncio.Event()
    stop = False

    async def child() -> None:
        async with gate.lease(children, "linked"):
            while not stop:
                async with gate.request(children):
                    await asyncio.sleep(0.001)

    async def turn() -> None:
        async with gate.lease(chat, "chat", run_id="chat"):
            started.set()

    tasks = [asyncio.create_task(child()) for _ in range(2)]
    await _settle()
    if isinstance(gate.governor, Told):
        gate.governor.told = min(gate.governor.told, 2)
    tasks.append(asyncio.create_task(turn()))
    await _settle()
    assert gate.make_room("chat")
    try:
        async with asyncio.timeout(0.5):
            _ = await started.wait()
    except TimeoutError:
        return False
    finally:
        stop = True
        _ = await asyncio.gather(*tasks)
    return True


async def test_a_pause_clears_every_sub_agent_whose_model_is_in_the_way():
    children = Endpoint(id="a", name="a", model="small", server="s", personal=True)
    chat = Endpoint(id="b", name="b", model="big", server="s", personal=True)
    assert await _pause_case(EndpointGate(Told(2)), children, chat)


async def test_a_pause_counts_only_the_room_left_after_the_level_fell():
    governor = Told(2)
    gate = EndpointGate(governor)
    started, stop = asyncio.Event(), False

    async def child() -> None:
        async with gate.lease(EP, "linked"):
            while not stop:
                async with gate.request(EP):
                    await asyncio.sleep(0.001)

    async def turn() -> None:
        async with gate.lease(EP, "chat", run_id="chat"):
            started.set()

    children = [asyncio.create_task(child()) for _ in range(2)]
    await _settle()
    governor.told = 1
    gate.settle("ep")
    chat = asyncio.create_task(turn())
    await _settle()
    assert gate.make_room("chat")
    async with asyncio.timeout(1):
        _ = await started.wait()
    stop = True
    _ = await asyncio.gather(*children, chat)


async def test_parallel_timed_calls_from_a_run_without_its_place_are_not_out_of_time():
    gate = EndpointGate(Told(1))
    chat_done = asyncio.Event()
    outcomes: list[str] = []

    async def call() -> None:
        try:
            async with served_timeout(0.05), gate.request(EP):
                outcomes.append("sent")
        except TimeoutError:
            outcomes.append("timed out")

    async def child() -> None:
        async with gate.lease(EP, "linked"):
            await _settle()
            _ = await asyncio.gather(*(call() for _ in range(3)))

    async def chat() -> None:
        async with gate.lease(EP, "chat", run_id="chat"):
            _ = await chat_done.wait()

    first = asyncio.create_task(child())
    await asyncio.sleep(0)
    second = asyncio.create_task(chat())
    await asyncio.sleep(0)
    assert gate.make_room("chat")
    await asyncio.sleep(0.15)
    chat_done.set()
    _ = await asyncio.gather(first, second)
    assert outcomes == ["sent"] * 3


async def test_a_task_left_waiting_when_its_lease_ends_takes_no_place():
    gate = EndpointGate(Told(1))
    hold = asyncio.Event()
    leftovers: list[asyncio.Task[None]] = []

    async def child() -> None:
        async with gate.lease(EP, "linked"):
            await _settle()
            leftovers.append(asyncio.create_task(take_place_back()))
            await _settle()

    async def chat() -> None:
        async with gate.lease(EP, "chat", run_id="chat"):
            _ = await hold.wait()

    first = asyncio.create_task(child())
    await asyncio.sleep(0)
    second = asyncio.create_task(chat())
    await asyncio.sleep(0)
    assert gate.make_room("chat")
    await first
    hold.set()
    async with asyncio.timeout(1):
        _ = await asyncio.gather(second, *leftovers)
    assert gate.snapshot("ep") == (0, 0)


async def test_a_task_that_outlives_its_timed_block_can_still_queue():
    gate = EndpointGate(Told(1))

    async def late() -> None:
        await asyncio.sleep(0.01)
        async with gate.request(EP):
            pass

    async with gate.request(EP):
        async with served_timeout(5):
            task = asyncio.create_task(late())
        await asyncio.sleep(0.03)
    await task


@pytest.mark.usefixtures("quick")
@pytest.mark.parametrize("seed", range(60))
async def test_everything_at_once_loses_no_place_and_never_hangs(seed: int):
    rng = random.Random(seed)
    governor = Told(rng.randint(1, 3))
    server = _Server(EndpointGate(governor))
    gate = server.gate
    endpoints = [
        Endpoint(id=f"{line}{model}", name="x", model=model, server=line, personal=True)
        for line in ("s1", "s2")
        for model in ("m1", "m2")
    ]
    crashed: list[BaseException] = []

    async def run(index: int) -> None:
        own = rng.choice(endpoints)
        async with gate.lease(own, rng.choice(["chat", "linked", "task"]), run_id=f"r{index}"):
            for _ in range(rng.randint(1, 4)):
                asks = [rng.choice([own, own, own, rng.choice(endpoints)]) for _ in range(2)]
                _ = await asyncio.gather(
                    *(server.ask(each, rng.random() / 400) for each in asks[: rng.randint(1, 2)])
                )
                await asyncio.sleep(rng.random() / 100)

    async def one_off() -> None:
        await server.ask(rng.choice(endpoints), rng.random() / 400)

    async def guarded(work: Awaitable[None]) -> None:
        await asyncio.sleep(rng.random() / 40)
        try:
            await work
        except (RuntimeError, asyncio.InvalidStateError) as exc:
            crashed.append(exc)

    tasks = [asyncio.create_task(guarded(run(index))) for index in range(8)]
    tasks += [asyncio.create_task(guarded(one_off())) for _ in range(6)]

    async def meddle() -> None:
        for _ in range(30):
            await asyncio.sleep(rng.random() / 200)
            match rng.randint(0, 3):
                case 0:
                    governor.told = rng.randint(1, 3)
                    for line in ("s1", "s2"):
                        gate.settle(line)
                case 1:
                    _ = gate.make_room(f"r{rng.randint(0, 7)}")
                case 2:
                    gate.promote(f"r{rng.randint(0, 7)}")
                case _:
                    _ = rng.choice(tasks).cancel()

    async with asyncio.timeout(20):
        ended = await asyncio.gather(meddle(), *tasks, return_exceptions=True)
    assert crashed == []
    assert all(each is None or isinstance(each, asyncio.CancelledError) for each in ended)
    assert gate.snapshot("s1") == gate.snapshot("s2") == (0, 0)
    assert server.open == 0
