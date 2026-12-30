"""Places given up and taken back: pausing, one-off requests, long tool calls, two servers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import override

import pytest

from runs import Endpoint, EndpointGate, WaitListener, outside_lease, take_place_back
from runs import endpoint_line as line_module
from runs.governor import Governor

ONE = Endpoint(id="ep", name="local", slots=1)
OTHER = Endpoint(id="other", name="other", slots=1)


async def _settle() -> None:
    for _ in range(8):
        await asyncio.sleep(0)


class Heard(WaitListener):
    def __init__(self) -> None:
        self.told: list[tuple[int, bool] | str] = []

    @override
    def queued(self, position: int, can_pause: bool) -> None:
        self.told.append((position, can_pause))

    @override
    def resumed(self) -> None:
        self.told.append("resumed")


class Told(Governor):
    """A governor whose level the test sets."""

    def __init__(self, level: int) -> None:
        super().__init__()
        self.told: int = level

    @override
    def level(self, endpoint: Endpoint) -> int | None:
        return self.told


class Turn:
    """A leased run driven a request at a time."""

    def __init__(
        self, gate: EndpointGate, kind: str, name: str, log: list[str], endpoint: Endpoint = ONE
    ) -> None:
        self.gate: EndpointGate = gate
        self.endpoint: Endpoint = endpoint
        self.kind: str = kind
        self.name: str = name
        self.log: list[str] = log
        self.heard: Heard = Heard()
        self._steps: asyncio.Queue[Callable[[], Awaitable[None]] | None] = asyncio.Queue()
        self.task: asyncio.Task[None] = asyncio.create_task(self._run())

    async def _run(self) -> None:
        async with self.gate.lease(self.endpoint, self.kind, run_id=self.name, listener=self.heard):
            self.log.append(f"{self.name} in")
            while (step := await self._steps.get()) is not None:
                await step()
        self.log.append(f"{self.name} out")

    def request(self, endpoint: Endpoint = ONE) -> asyncio.Event:
        """Make a request that ends when the returned event is set."""
        done = asyncio.Event()

        async def step() -> None:
            async with self.gate.request(endpoint):
                self.log.append(f"{self.name} asks {endpoint.id}")
                _ = await done.wait()

        self.do(step)
        return done

    def do(self, step: Callable[[], Awaitable[None]]) -> None:
        self._steps.put_nowait(step)

    def finish(self) -> None:
        self._steps.put_nowait(None)


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(line_module, "ONE_OFF_PATIENCE_S", 0.02)
    monkeypatch.setattr(line_module, "IDLE_PATIENCE_S", 0.02)


async def _one_off(gate: EndpointGate, log: list[str], done: asyncio.Event) -> None:
    async with gate.request(ONE):
        log.append("one-off in")
        _ = await done.wait()
    log.append("one-off out")


async def test_a_paused_run_finishes_its_request_then_waits_out_the_operators_turn():
    gate, log = EndpointGate(), list[str]()
    child = Turn(gate, "linked", "child", log)
    first = child.request()
    await _settle()
    chat = Turn(gate, "chat", "chat", log)
    await _settle()
    assert chat.heard.told == [(1, True)]

    assert gate.make_room("chat")
    await _settle()
    # Nothing more to ask for, and the request in flight is left to finish.
    assert chat.heard.told == [(1, True), (1, False)]
    assert log == ["child in", "child asks ep"]

    second = child.request()
    first.set()
    await _settle()
    assert log[2:] == ["chat in"]
    assert child.heard.told == [(1, False)]

    chat.finish()
    await _settle()
    assert log[3:] == ["chat out", "child asks ep"]
    assert child.heard.told == [(1, False), "resumed"]
    second.set()
    child.finish()
    _ = await asyncio.gather(child.task, chat.task)
    assert gate.snapshot("ep") == (0, 0)


async def test_only_a_waiting_run_can_ask_and_only_unattended_work_steps_aside():
    gate, log = EndpointGate(), list[str]()
    holder = Turn(gate, "chat", "holder", log)
    await _settle()
    waiting = Turn(gate, "chat", "waiting", log)
    await _settle()
    assert waiting.heard.told == [(1, False)]
    assert not gate.make_room("waiting")
    assert not gate.make_room("holder")
    assert not gate.make_room("unknown")
    holder.finish()
    waiting.finish()
    _ = await asyncio.gather(holder.task, waiting.task)


async def test_the_newest_of_the_least_urgent_steps_aside():
    gate, log = EndpointGate(), list[str]()
    three = Endpoint(id="ep", name="local", slots=3)
    kinds = {"old": "linked", "new": "linked", "routine": "task"}
    holders = {name: Turn(gate, kind, name, log, three) for name, kind in kinds.items()}
    await _settle()
    chat = Turn(gate, "chat", "chat", log, three)
    await _settle()
    assert gate.make_room("chat")
    asked = [turn.request() for turn in holders.values()]
    await _settle()
    assert log[3:] == ["chat in", "old asks ep", "routine asks ep"]
    for done in asked:
        done.set()
    for turn in (*holders.values(), chat):
        turn.finish()
    _ = await asyncio.gather(*(turn.task for turn in holders.values()), chat.task)
    assert gate.snapshot("ep") == (0, 0)


async def test_a_promoted_run_goes_first_and_is_not_pausable():
    gate, log = EndpointGate(), list[str]()
    holder = Turn(gate, "chat", "holder", log)
    await _settle()
    ahead = Turn(gate, "linked", "ahead", log)
    wake = Turn(gate, "wake", "wake", log)
    await _settle()
    gate.promote("wake")
    holder.finish()
    await _settle()
    assert log == ["holder in", "holder out", "wake in"]
    chat = Turn(gate, "chat", "chat", log)
    await _settle()
    assert not gate.make_room("chat")
    for turn in (wake, chat, ahead):
        turn.finish()
    _ = await asyncio.gather(*(turn.task for turn in (holder, ahead, wake, chat)))


@pytest.mark.usefixtures("quick")
async def test_a_one_off_request_goes_between_a_runs_requests():
    gate, log = EndpointGate(), list[str]()
    turn = Turn(gate, "chat", "chat", log)
    first = turn.request()
    await _settle()
    done = asyncio.Event()
    one_off = asyncio.create_task(_one_off(gate, log, done))
    await asyncio.sleep(0.05)
    assert log == ["chat in", "chat asks ep"]

    second = turn.request()
    first.set()
    await _settle()
    # Its place is lent, so the run's next request waits for the one-off to end.
    assert log[2:] == ["one-off in"]
    assert gate.snapshot("ep") == (1, 0)
    done.set()
    await _settle()
    assert log[3:] == ["one-off out", "chat asks ep"]
    second.set()
    turn.finish()
    _ = await asyncio.gather(one_off, turn.task)
    assert gate.snapshot("ep") == (0, 0)


@pytest.mark.usefixtures("quick")
async def test_a_one_off_that_outlives_the_run_still_counts():
    gate, log = EndpointGate(), list[str]()
    turn = Turn(gate, "chat", "chat", log)
    await _settle()
    done = asyncio.Event()
    one_off = asyncio.create_task(_one_off(gate, log, done))
    await asyncio.sleep(0.05)
    turn.finish()
    await turn.task
    assert gate.snapshot("ep") == (1, 0)
    after = Turn(gate, "chat", "after", log)
    await _settle()
    assert log[-1] == "chat out"
    done.set()
    after.finish()
    _ = await asyncio.gather(one_off, after.task)
    assert gate.snapshot("ep") == (0, 0)


@pytest.mark.usefixtures("quick")
async def test_one_off_requests_do_not_starve_the_run_they_go_between():
    gate, log = EndpointGate(), list[str]()
    turn = Turn(gate, "chat", "chat", log)
    first = turn.request()
    await _settle()
    done = asyncio.Event()
    done.set()
    crowd = [asyncio.create_task(_one_off(gate, log, done)) for _ in range(3)]
    await asyncio.sleep(0.05)
    second = turn.request()
    first.set()
    await _settle()
    assert log[2:5] == ["one-off in", "one-off out", "chat asks ep"]
    second.set()
    turn.finish()
    _ = await asyncio.gather(*crowd, turn.task)


@pytest.mark.usefixtures("quick")
async def test_a_long_tool_call_lets_a_waiting_run_in_and_the_operator_gets_the_place_back():
    gate, log = EndpointGate(), list[str]()
    chat = Turn(gate, "chat", "chat", log)
    await _settle()
    child = Turn(gate, "linked", "child", log)
    working = child.request()
    await _settle()
    assert log == ["chat in"]
    await asyncio.sleep(0.05)
    assert log == ["chat in", "child in", "child asks ep"]

    # The operator's turn is back from its tool: the child steps aside after its request.
    answer = chat.request()
    more = child.request()
    await _settle()
    assert log[3:] == []
    working.set()
    await _settle()
    assert log[3:] == ["chat asks ep"]
    answer.set()
    chat.finish()
    await _settle()
    assert log[4:] == ["chat out", "child asks ep"]
    more.set()
    child.finish()
    _ = await asyncio.gather(chat.task, child.task)


@pytest.mark.usefixtures("quick")
async def test_a_run_with_a_slow_prompt_keeps_its_idle_place_longer():
    gate, log = EndpointGate(), list[str]()
    chat = Turn(gate, "chat", "chat", log)
    await _settle()

    async def read_slowly() -> None:
        async with gate.request(ONE) as place:
            place.read_s = 30.0

    chat.do(read_slowly)
    await _settle()
    child = Turn(gate, "linked", "child", log)
    await asyncio.sleep(0.05)
    assert gate.snapshot("ep") == (1, 1)
    chat.finish()
    child.finish()
    _ = await asyncio.gather(chat.task, child.task)


async def test_two_runs_that_need_each_others_server_both_finish():
    gate, done = EndpointGate(), list[str]()
    ready = asyncio.Barrier(2)

    async def run(own: Endpoint, second: Endpoint) -> None:
        async with gate.lease(own, "linked"):
            _ = await ready.wait()
            async with gate.request(second):
                await asyncio.sleep(0.01)
            async with gate.request(own):
                await asyncio.sleep(0.01)
            done.append(own.id)

    async with asyncio.timeout(2):
        _ = await asyncio.gather(run(ONE, OTHER), run(OTHER, ONE))
    assert sorted(done) == ["ep", "other"]
    assert gate.snapshot("ep") == gate.snapshot("other") == (0, 0)


async def test_a_run_keeps_its_place_while_a_second_server_has_room():
    gate = EndpointGate()
    async with gate.lease(ONE, "chat"), gate.request(OTHER):
        assert gate.snapshot("ep") == gate.snapshot("other") == (1, 0)


async def test_a_run_that_ends_without_its_place_releases_nothing():
    gate, log = EndpointGate(), list[str]()
    child = Turn(gate, "linked", "child", log)
    await _settle()
    chat = Turn(gate, "chat", "chat", log)
    await _settle()
    assert gate.make_room("chat")
    await _settle()
    child.finish()
    await child.task
    assert gate.snapshot("ep") == (1, 0)
    chat.finish()
    await chat.task
    assert gate.snapshot("ep") == (0, 0)


async def test_a_run_cancelled_while_waiting_for_its_place_back_leaves_the_line():
    gate, log = EndpointGate(), list[str]()
    child = Turn(gate, "linked", "child", log)
    await _settle()
    chat = Turn(gate, "chat", "chat", log)
    await _settle()
    assert gate.make_room("chat")
    _ = child.request()
    await _settle()
    assert gate.snapshot("ep") == (1, 1)
    _ = child.task.cancel()
    _ = await asyncio.gather(child.task, return_exceptions=True)
    assert gate.snapshot("ep") == (1, 0)
    chat.finish()
    await chat.task
    assert gate.snapshot("ep") == (0, 0)


async def test_a_run_cancelled_as_its_place_comes_back_gives_it_up():
    gate, log = EndpointGate(), list[str]()
    child = Turn(gate, "linked", "child", log)
    await _settle()
    chat = Turn(gate, "chat", "chat", log)
    await _settle()
    assert gate.make_room("chat")
    _ = child.request()
    await _settle()
    chat.finish()
    while "chat out" not in log:
        await asyncio.sleep(0)
    _ = child.task.cancel()
    _ = await asyncio.gather(child.task, chat.task, return_exceptions=True)
    assert gate.snapshot("ep") == (0, 0)


async def test_a_lower_level_sheds_unattended_runs_and_a_higher_one_lets_them_back():
    governor = Told(3)
    gate, log = EndpointGate(governor), list[str]()
    open_ended = Endpoint(id="ep", name="local")
    done = asyncio.Event()

    async def held(kind: str) -> None:
        async with gate.lease(open_ended, kind):
            _ = await done.wait()
            await take_place_back()
            log.append(kind)

    tasks = [asyncio.create_task(held(kind)) for kind in ("chat", "linked", "wake")]
    await _settle()
    governor.told = 1
    gate.settle("ep")
    assert gate.snapshot("ep") == (1, 0)
    done.set()
    await _settle()
    _ = await asyncio.gather(*tasks)
    assert log == ["chat", "linked", "wake"]


async def test_the_operators_turns_are_never_shed():
    governor = Told(2)
    gate = EndpointGate(governor)
    open_ended = Endpoint(id="ep", name="local")
    async with gate.lease(open_ended, "chat"), gate.lease(open_ended, "chat"):
        governor.told = 1
        gate.settle("ep")
        assert gate.snapshot("ep") == (2, 0)


async def test_a_personal_server_serves_one_model_at_a_time():
    gate, log = EndpointGate(Told(3)), list[str]()
    hold = asyncio.Event()

    async def held(model: str) -> None:
        endpoint = Endpoint(id=model, name=model, model=model, server="s", personal=True)
        async with gate.lease(endpoint, "chat"):
            log.append(model)
            _ = await hold.wait()

    tasks = [asyncio.create_task(held(model)) for model in ("a", "a", "b")]
    await _settle()
    assert log == ["a", "a"]
    assert gate.snapshot("s") == (2, 1)
    hold.set()
    _ = await asyncio.gather(*tasks)
    assert log == ["a", "a", "b"]


async def test_a_task_outside_the_lease_does_not_take_the_runs_place_back():
    gate = EndpointGate()
    async with gate.lease(ONE, "chat"):
        await asyncio.create_task(take_place_back(), context=outside_lease())
        assert gate.snapshot("ep") == (1, 0)
