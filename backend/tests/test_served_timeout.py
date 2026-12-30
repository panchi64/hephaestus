"""Time limits on model work, which must not count the wait for an endpoint."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import AsyncIterator

import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelRequestTimeout
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.function import AgentInfo, FunctionModel

from runs import Endpoint, EndpointGate, served_timeout
from services.gated_model import EndpointGatedModel

ONE = Endpoint(id="ep", name="local", capacity=1)
TWO = Endpoint(id="other", name="other", capacity=1)


async def _hold(gate: EndpointGate, endpoint: Endpoint, seconds: float) -> None:
    async with gate.lease(endpoint, "chat"):
        await asyncio.sleep(seconds)


async def _held(gate: EndpointGate, endpoint: Endpoint, seconds: float) -> asyncio.Task[None]:
    task = asyncio.create_task(_hold(gate, endpoint, seconds), context=contextvars.Context())
    await asyncio.sleep(0)
    return task


async def test_the_wait_in_line_does_not_spend_the_budget():
    gate = EndpointGate()
    holder = await _held(gate, ONE, 0.2)
    async with served_timeout(0.1), gate.request(ONE):
        await asyncio.sleep(0.02)
    await holder


async def test_the_work_itself_is_still_bounded_after_a_wait():
    gate = EndpointGate()
    holder = await _held(gate, ONE, 0.05)
    with pytest.raises(TimeoutError):
        async with served_timeout(0.05), gate.request(ONE):
            await asyncio.sleep(5)
    await holder
    assert gate.snapshot("ep") == (0, 0)


async def test_every_enclosing_budget_is_held_and_none_means_no_limit():
    gate = EndpointGate()
    holder = await _held(gate, ONE, 0.2)
    async with served_timeout(0.1), served_timeout(0.05), served_timeout(None):
        async with gate.request(ONE):
            pass
    await holder


async def test_a_cancel_during_the_wait_is_not_turned_into_a_timeout():
    gate = EndpointGate()
    holder = await _held(gate, ONE, 0.2)

    async def work() -> None:
        async with served_timeout(0.1), gate.request(ONE):
            pass

    waiting = asyncio.create_task(work())
    await asyncio.sleep(0.02)
    _ = waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    await holder


def _streaming(delay_s: float) -> Model:
    async def stream(_messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        await asyncio.sleep(delay_s)
        yield "ok"

    return FunctionModel(stream_function=stream)


async def _ask(model: Model) -> str:
    agent = Agent(model, model_settings={"first_event_timeout": 0.1})
    async with agent.run_stream("hi") as result:
        return await result.get_output()


async def test_a_queued_request_is_not_out_of_time_before_it_is_sent():
    gate = EndpointGate()
    holder = await _held(gate, ONE, 0.25)
    assert await _ask(EndpointGatedModel(_streaming(0), gate, ONE)) == "ok"
    await holder


async def test_a_silent_model_still_runs_out_of_time_once_admitted():
    gate = EndpointGate()
    with pytest.raises(ModelRequestTimeout) as caught:
        _ = await _ask(EndpointGatedModel(_streaming(5), gate, ONE))
    assert caught.value.setting == "first_event_timeout"
    assert gate.snapshot("ep") == (0, 0)


async def test_a_queued_fallback_gets_its_whole_budget_too():
    gate = EndpointGate()
    holder = await _held(gate, TWO, 0.3)
    chain = FallbackModel(
        EndpointGatedModel(_streaming(5), gate, ONE),
        EndpointGatedModel(_streaming(0), gate, TWO),
    )
    assert await _ask(chain) == "ok"
    await holder
