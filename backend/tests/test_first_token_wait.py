"""Reading a long prompt is silent, and that silence is not a stalled run.

The inactivity watchdog stops a run that emits nothing for its bound. A local model reading a
cold, long prompt emits nothing for as long as the read takes, so the wait for each request's
first part holds the clock open, and the first-token bound is what stops a server that never
answers.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.function import AgentInfo, FunctionModel

import agent.engine as engine
import agent.turn as turn
from agent import build_chat_orchestrator
from agent.emit import SIDE_RUN
from agent.factory import build_agent
from agent.turn import turn_deps
from core.config import Settings
from runs import LimitNotice, Run, RunRegistry, RunStatus, RunStream

from ._helpers import bodies_of


def _answers_after(delay_s: float) -> FunctionModel:
    async def stream_fn(_messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        await asyncio.sleep(delay_s)
        yield "read it all"

    return FunctionModel(stream_function=stream_fn)


def _bound(monkeypatch: pytest.MonkeyPatch, first_token_timeout_s: float | None) -> None:
    monkeypatch.setattr(
        engine, "get_settings", lambda: Settings(first_token_timeout_s=first_token_timeout_s)
    )


async def test_a_slow_first_token_outlasts_the_inactivity_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _bound(monkeypatch, 30.0)
    registry = RunRegistry(inactivity_timeout_s=0.2)
    orchestrator = build_chat_orchestrator("summarize", model=_answers_after(0.6), categories={})
    run = registry.submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()
    assert run.status is RunStatus.done


async def test_without_the_bound_the_same_wait_is_stopped_as_idle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _bound(monkeypatch, None)
    registry = RunRegistry(inactivity_timeout_s=0.2)
    orchestrator = build_chat_orchestrator("summarize", model=_answers_after(0.6), categories={})
    run = registry.submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()
    assert run.status is RunStatus.blocked


async def test_a_server_that_never_answers_is_stopped_at_the_first_token_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _bound(monkeypatch, 0.2)
    registry = RunRegistry(inactivity_timeout_s=None)
    orchestrator = build_chat_orchestrator("summarize", model=_answers_after(30.0), categories={})
    run = registry.submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()
    assert run.status is RunStatus.blocked
    [notice] = [n for n in bodies_of(run, LimitNotice) if n.limit == "time"]
    assert "the model sent nothing" in notice.message


async def test_a_stalled_endpoint_falls_back_to_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _bound(monkeypatch, 0.2)
    registry = RunRegistry(inactivity_timeout_s=None)
    chain = FallbackModel(_answers_after(30.0), _answers_after(0.0))
    orchestrator = build_chat_orchestrator("summarize", model=chain, categories={})
    run = registry.submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()
    assert run.status is RunStatus.done


async def test_a_chain_that_never_answers_is_stopped_at_the_first_token_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _bound(monkeypatch, 0.2)
    registry = RunRegistry(inactivity_timeout_s=None)
    chain = FallbackModel(_answers_after(30.0), _answers_after(30.0))
    orchestrator = build_chat_orchestrator("summarize", model=chain, categories={})
    run = registry.submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()
    assert run.status is RunStatus.blocked
    assert run.end_code == "first_token"


def _fails(status: int, message: str = "nope") -> FunctionModel:
    async def stream_fn(_messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        if status:
            raise ModelHTTPError(status, "m", message)
        yield "unreachable"

    return FunctionModel(stream_function=stream_fn)


async def _run_on(
    monkeypatch: pytest.MonkeyPatch, chain: FallbackModel, bound: float = 0.2
) -> Run:
    _bound(monkeypatch, bound)
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))
    orchestrator = build_chat_orchestrator("summarize", model=chain, categories={})
    run = RunRegistry(inactivity_timeout_s=None).submit(
        kind="chat", owner_id="operator", orchestrator=orchestrator
    )
    await run.wait()
    return run


@pytest.mark.parametrize("stalled_first", [True, False])
async def test_another_endpoints_refusal_is_not_hidden_by_a_timeout(
    monkeypatch: pytest.MonkeyPatch, stalled_first: bool
) -> None:
    stalled, refused = _answers_after(30.0), _fails(401, "bad key")
    models = (stalled, refused) if stalled_first else (refused, stalled)
    run = await _run_on(monkeypatch, FallbackModel(*models))
    assert run.status is RunStatus.error
    assert "401" in (run.error or "")


async def test_nested_chains_that_never_answer_stop_at_the_first_token_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inner = FallbackModel(_answers_after(30.0), _answers_after(30.0))
    run = await _run_on(monkeypatch, FallbackModel(_answers_after(30.0), inner))
    assert run.end_code == "first_token"


async def test_a_chain_that_fails_transiently_is_sent_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = await _run_on(monkeypatch, FallbackModel(_fails(503), _fails(529)))
    assert [n for n in bodies_of(run, LimitNotice) if n.limit == "continue"]


async def test_a_chain_that_overflows_everywhere_stops_as_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    overflow = _fails(400, "maximum context length exceeded")
    run = await _run_on(monkeypatch, FallbackModel(overflow, overflow))
    assert run.end_code == "context_overflow"


async def test_an_unreachable_backup_does_not_hide_a_prompt_that_is_too_long(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    overflow = _fails(400, "maximum context length exceeded")
    run = await _run_on(monkeypatch, FallbackModel(overflow, _fails(503)))
    assert run.end_code == "context_overflow"


@pytest.mark.parametrize(("metadata", "bound"), [(None, 7.0), ({SIDE_RUN: True}, None)])
async def test_only_a_turns_own_requests_carry_the_bound(
    metadata: dict[str, object] | None, bound: float | None
) -> None:
    seen: list[float | None] = []

    async def stream_fn(_messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        seen.append((info.model_settings or {}).get("first_event_timeout"))
        yield "ok"

    agent = build_agent(
        FunctionModel(stream_function=stream_fn), categories={}, first_event_timeout_s=7.0
    )
    deps = turn_deps(Run(id="r", kind="chat", owner_id="operator", stream=RunStream()))
    async with agent.run_stream("go", deps=deps, metadata=metadata) as result:
        _ = await result.get_output()
    assert seen == [bound]
