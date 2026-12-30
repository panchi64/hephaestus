"""What the gated model tells the governor about real requests."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx2
import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import (
    ModelConnectionError,
    ModelHTTPError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelRequestTimeout,
)
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel

from runs import Endpoint, EndpointGate
from services.gated_model import EndpointGatedModel
from services.model_overload import overload_reason

CLOUD = Endpoint(id="cloud", name="cloud", model="m")


@pytest.mark.parametrize(
    ("exc", "overload"),
    [
        (ModelHTTPError(429, "m"), True),
        (ModelHTTPError(503, "m"), True),
        (ModelHTTPError(529, "m"), True),
        (ModelRateLimitError("m", "slow down"), True),
        (ModelRequestTimeout("m", 5.0), True),
        (ModelConnectionError("m", "reset", phase="read"), True),
        (httpx2.ReadError("reset"), True),
        (ModelHTTPError(500, "m"), False),
        (ModelHTTPError(400, "m"), False),
        (ModelQuotaExceededError("m", "no credit"), False),
        (ModelConnectionError("m", "refused", phase="connect"), False),
        (httpx2.ConnectError("refused"), False),
        (ValueError("bug"), False),
    ],
    ids=str,
)
def test_only_signs_of_load_count_as_overload(exc: Exception, overload: bool):
    assert (overload_reason(exc) is not None) is overload


def _answering(delay_s: float = 0.0) -> Model:
    async def stream(_messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        await asyncio.sleep(delay_s)
        for word in ["one ", "two ", "three"]:
            yield word
            await asyncio.sleep(0.01)

    return FunctionModel(stream_function=stream)


async def _ask(model: Model) -> str:
    async with Agent(model).run_stream("hi") as result:
        return await result.get_output()


async def test_a_finished_stream_is_learned_from_and_sizes_the_next_prompt():
    gate = EndpointGate()
    model = EndpointGatedModel(_answering(), gate, CLOUD)
    async with gate.lease(CLOUD, "chat"):
        for _ in range(5):
            assert await _ask(model) == "one two three"
        async with gate.request(CLOUD) as place:
            assert place.context_tokens > 0
            assert place.read_s > 0
    assert gate.snapshot("cloud") == (0, 0)


async def test_requests_that_run_out_of_time_together_cut_the_server():
    gate = EndpointGate()
    agent = Agent(
        EndpointGatedModel(_answering(5), gate, CLOUD),
        model_settings={"first_event_timeout": 0.2},
    )

    async def ask() -> None:
        async with agent.run_stream("hi") as result:
            _ = await result.get_output()

    assert gate.governor.level(CLOUD) is None
    ended = await asyncio.gather(*(ask() for _ in range(4)), return_exceptions=True)
    assert all(isinstance(each, ModelRequestTimeout) for each in ended)
    assert gate.governor.level(CLOUD) == 2
    assert gate.snapshot("cloud") == (0, 0)
