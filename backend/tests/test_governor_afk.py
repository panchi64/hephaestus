"""A person being away is never evidence against a server or this computer."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

from routes.deps import app_state
from runs import Endpoint, EndpointGate
from runs.governor import TICK_S, Governor
from services.gated_model import EndpointGatedModel

from ._helpers import await_parked, client_app, swap_tool_catalog
from ._json import json_body, s
from ._model_server_sim import FakeClock, ServerSpec, Simulation
from .test_approval_routes import danger_categories, install_sensitive_tool

HOUR = 3600.0


async def _mid_trial(seed: int) -> Simulation:
    sim = Simulation(seed, ServerSpec(lambda n: {1: 1.0, 2: 1.7}.get(n, 1.8), agents=4))
    while sim.governor.standing(sim.endpoint).trial is None:
        await sim.run(TICK_S)
    return sim


async def test_twelve_hours_without_an_answer_change_nothing_in_the_middle_of_a_trial():
    sim = await _mid_trial(1)
    await sim.wait_on_somebody()
    before = sim.governor.standing(sim.endpoint)
    assert before.trial is not None
    await sim.run(12 * HOUR)
    assert sim.governor.standing(sim.endpoint) == before
    sim.answered()
    await sim.run(HOUR)
    assert sim.governor.standing(sim.endpoint) != before


async def test_twelve_hours_without_an_answer_change_nothing_at_a_settled_level():
    sim = Simulation(2, ServerSpec(lambda n: {1: 1.0, 2: 1.7}.get(n, 1.8), agents=4))
    await sim.run(2 * HOUR)
    await sim.wait_on_somebody()
    before = sim.governor.standing(sim.endpoint)
    await sim.run(12 * HOUR)
    assert sim.governor.standing(sim.endpoint) == before


async def test_a_night_asleep_with_requests_open_changes_nothing():
    sim = await _mid_trial(3)
    while sim.open < 2:
        await sim.run(TICK_S)
    before = sim.governor.standing(sim.endpoint)
    # The monotonic clock stops while the computer sleeps, and the connections are dead
    # by the time it wakes.
    sim.clock.slept += 8 * HOUR
    for agent in sim.crew:
        if agent.request is not None:
            agent.request.overloaded("a dropped connection")
            agent.request = None
    assert sim.governor.standing(sim.endpoint) == before


async def test_failures_while_the_network_comes_back_after_a_sleep_change_nothing():
    clock = FakeClock()
    governor = Governor(clock=clock.clock, wall=clock.wall)
    endpoint = Endpoint(id="cloud", name="cloud", model="m")
    clock.slept += HOUR
    await governor.tick()
    clock.now += 5
    first = governor.sent(endpoint, context_tokens=1, before_tokens=0)
    _ = governor.sent(endpoint, context_tokens=1, before_tokens=0)
    first.overloaded("a dropped connection")
    assert governor.level(endpoint) is None


async def test_requests_open_while_the_app_was_held_up_are_not_judged():
    clock = FakeClock()
    governor = Governor(clock=clock.clock, wall=clock.wall)
    endpoint = Endpoint(id="cloud", name="cloud", model="m")
    for _ in range(2):
        governor.sent(endpoint, context_tokens=1, before_tokens=0).output()
    clock.now += 300
    await governor.tick()
    assert governor.level(endpoint) is None


async def test_a_stopped_request_is_not_judged():
    async def never(_messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        await asyncio.sleep(60)
        yield "late"

    endpoint = Endpoint(id="cloud", name="cloud", model="m")
    gate = EndpointGate()
    agent = Agent(EndpointGatedModel(FunctionModel(stream_function=never), gate, endpoint))

    async def ask() -> None:
        async with agent.run_stream("hi") as result:
            _ = await result.get_output()

    tasks = [asyncio.create_task(ask()) for _ in range(3)]
    async with asyncio.timeout(10):
        while gate.snapshot("cloud") != (3, 0):
            await asyncio.sleep(0.01)
    before = gate.governor.standing(endpoint)
    for task in tasks:
        _ = task.cancel()
    _ = await asyncio.gather(*tasks, return_exceptions=True)
    assert gate.snapshot("cloud") == (0, 0)
    assert gate.governor.standing(endpoint) == before


async def test_a_run_waiting_for_an_approval_holds_nothing_on_its_server(
    monkeypatch: pytest.MonkeyPatch,
):
    install_sensitive_tool(monkeypatch)
    async with client_app() as (client, app):
        swap_tool_catalog(app, danger_categories())
        run_id = s(json_body(await client.post("/chat", json={"prompt": "delete it"}))["run_id"])
        run = await await_parked(app, run_id)
        assert run.task is not None
        await run.task
        runs = app_state(app).runs
        key = run.endpoint.key if run.endpoint is not None else ""
        assert runs.endpoints.snapshot(key) == (0, 0)
        assert runs.lanes.in_use == 0
