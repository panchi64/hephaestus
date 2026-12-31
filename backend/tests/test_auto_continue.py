"""A turn has no request budget, and a request cut short, by a transient model error or once by
the output limit, is sent again from the last complete request in the same run."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager

import pytest
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.exceptions import (
    ModelEmptyResponseError,
    ModelHTTPError,
    ModelInvalidResponseError,
    ModelQuotaExceededError,
    ModelTimeoutError,
)
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolCallPart, ToolReturnPart
from pydantic_ai.models import ModelRequestParameters, StreamedResponse
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.settings import ModelSettings

import agent.engine as engine
import agent.turn as turn
from agent import build_chat_orchestrator
from core.config import Settings
from runs import AnswerRetracted, LimitNotice, RunRegistry, RunStatus
from runs.events.tools import ToolCompleted, ToolFailed, ToolStarted
from tools import RunDeps

from ._helpers import bodies_of


def _work_toolset(*, fail: bool = False) -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain(metadata={"reach": "read"})
    def step(n: int) -> str:
        if fail:
            raise RuntimeError("broken")
        return f"step {n} done"

    return toolset


def _returns(messages: list[ModelMessage]) -> int:
    return sum(
        1
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    )


def _calls(messages: list[ModelMessage]) -> list[dict[str, object]]:
    return [
        part.args_as_dict()
        for message in messages
        for part in message.parts
        if isinstance(part, ToolCallPart)
    ]


def _works_for(calls: int) -> FunctionModel:
    """Calls ``work_step`` once per request until it has made ``calls`` calls, then answers."""

    async def stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        made = _returns(messages)
        if made >= calls:
            yield "all done"
        else:
            yield {0: DeltaToolCall(name="work_step", json_args=json.dumps({"n": made}))}

    return FunctionModel(stream_function=stream_fn)


def _settings(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setattr(engine, "get_settings", lambda: settings)


async def _run(model: FunctionModel, toolset: FunctionToolset[RunDeps]):
    orchestrator = build_chat_orchestrator("do the work", model=model, categories={"work": toolset})
    run = RunRegistry().submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()
    return run


async def test_a_long_turn_runs_past_the_library_default_request_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # pydantic-ai caps a run at 50 requests unless told otherwise.
    _settings(monkeypatch, Settings())
    run = await _run(_works_for(70), _work_toolset())
    assert run.status is RunStatus.done
    assert bodies_of(run, LimitNotice) == []


def _raises_first(error: Exception) -> FunctionModel:
    attempts = 0

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise error
        yield "answered"

    return FunctionModel(stream_function=stream_fn)


def _fails_first(status: int) -> FunctionModel:
    return _raises_first(ModelHTTPError(status_code=status, model_name="m", body="overloaded"))


async def test_an_overloaded_server_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, Settings(auto_continue_transient_max=2))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))
    run = await _run(_fails_first(503), _work_toolset())
    assert run.status is RunStatus.done
    assert [n.limit for n in bodies_of(run, LimitNotice)] == ["continue"]


async def test_a_retried_answer_takes_back_what_the_cut_stream_showed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The live bubble otherwise shows the first half and then the whole answer after it.
    _settings(monkeypatch, Settings(auto_continue_transient_max=2))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))
    attempts = 0

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            yield "half an ans"
            raise ModelHTTPError(status_code=502, model_name="m", body="stream cut")
        yield "the full answer"

    run = await _run(FunctionModel(stream_function=stream_fn), _work_toolset())
    assert run.status is RunStatus.done
    [retracted] = bodies_of(run, AnswerRetracted)
    assert (retracted.text_chars, retracted.thinking_chars) == (len("half an ans"), 0)


async def test_a_refused_request_is_not_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, Settings(auto_continue_transient_max=2))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))
    run = await _run(_fails_first(401), _work_toolset())
    assert run.status is RunStatus.error
    assert not bodies_of(run, LimitNotice)


async def test_an_exhausted_quota_is_not_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    # It arrives as a 429 like a rate limit, but waiting does not refill an account.
    _settings(monkeypatch, Settings(auto_continue_transient_max=2))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))
    quota = ModelHTTPError.for_category(
        ModelQuotaExceededError, status_code=429, model_name="m", body="insufficient_quota"
    )
    run = await _run(_raises_first(quota), _work_toolset())
    assert run.status is RunStatus.error
    assert not bodies_of(run, LimitNotice)


async def test_a_provider_timeout_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, Settings(auto_continue_transient_max=2))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))
    timed_out = ModelHTTPError.for_category(
        ModelTimeoutError, status_code=408, model_name="m", body="timed out"
    )
    run = await _run(_raises_first(timed_out), _work_toolset())
    assert run.status is RunStatus.done
    assert [n.limit for n in bodies_of(run, LimitNotice)] == ["continue"]


async def test_an_empty_response_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, Settings(auto_continue_transient_max=2))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))
    empty = ModelEmptyResponseError("m", "the model returned nothing")
    run = await _run(_raises_first(empty), _work_toolset())
    assert run.status is RunStatus.done
    assert [n.limit for n in bodies_of(run, LimitNotice)] == ["continue"]


class _CutOff(FunctionModel):
    """Works once, then runs past its output limit in a call to ``cut_tool`` ``cuts`` times,
    then answers. ``pattern`` spells out other orders: a letter per request, ``w`` for work
    and ``c`` for a cut."""

    def __init__(self, cuts: int = 0, cut_tool: str = "work_step", pattern: str = "") -> None:
        self.seen: list[list[ModelMessage]] = []
        self.pattern: str = pattern or "w" + "c" * cuts

        async def stream_fn(
            messages: list[ModelMessage], _info: AgentInfo
        ) -> AsyncIterator[str | DeltaToolCalls]:
            self.seen.append(messages)
            if self._now == "w":
                n = len(self.seen)
                yield {0: DeltaToolCall(name="work_step", json_args=f'{{"n": {n}}}')}
            elif self._cutting:
                yield "half a beat"
                yield {
                    1: DeltaToolCall(name="work_step", json_args='{"n": 2}'),
                    2: DeltaToolCall(name=cut_tool, json_args='{"n": '),
                }
            else:
                yield "all done"

        super().__init__(stream_function=stream_fn)

    @property
    def _now(self) -> str:
        return self.pattern[len(self.seen) - 1 : len(self.seen)]

    @property
    def _cutting(self) -> bool:
        return self._now == "c"

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[object] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        async with super().request_stream(
            messages, model_settings, model_request_parameters, run_context
        ) as response:
            if self._cutting:
                response.finish_reason = "length"
            yield response


async def test_a_response_cut_at_the_output_limit_is_dropped_and_the_turn_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _settings(monkeypatch, Settings())
    model = _CutOff(cuts=1)
    run = await _run(model, _work_toolset())

    assert run.status is RunStatus.done
    assert [n.limit for n in bodies_of(run, LimitNotice)] == ["continue"]
    [retracted] = bodies_of(run, AnswerRetracted)
    assert retracted.text_chars == len("half a beat")
    resent = model.seen[-1]
    assert _returns(resent) == 1
    assert _calls(resent) == [{"n": 1}]
    assert turn.OUTPUT_LIMIT_NOTICE in str(resent[-1])
    # The whole call beside the cut one had its card opened, and never ran.
    started = {body.tool_call_id for body in bodies_of(run, ToolStarted)}
    ended = (*bodies_of(run, ToolCompleted), *bodies_of(run, ToolFailed))
    settled = {body.tool_call_id for body in ended}
    assert started <= settled


async def test_a_call_that_ran_before_the_cut_was_found_keeps_its_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The library validates a call that asks for approval only once the others have run.
    _settings(monkeypatch, Settings())
    toolset = _work_toolset()

    @toolset.tool_plain(requires_approval=True)
    def send(n: int) -> str:
        return f"sent {n}"

    model = _CutOff(cuts=1, cut_tool="work_send")
    run = await _run(model, toolset)

    assert run.status is RunStatus.done
    resent = model.seen[-1]
    assert _calls(resent) == [{"n": 1}, {"n": 2}]
    assert _returns(resent) == 2
    assert not bodies_of(run, AnswerRetracted)


async def test_a_second_cut_response_stops_the_turn_with_a_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _settings(monkeypatch, Settings())
    model = _CutOff(cuts=2)
    run = await _run(model, _work_toolset())

    assert run.status is RunStatus.blocked
    assert run.detail == turn.OUTPUT_LIMIT_DETAIL
    assert run.end_code == "retries"
    assert len(model.seen) == 3


@pytest.mark.parametrize("pattern", ["wcwc", "wcwcwwc"])
async def test_a_cut_after_a_whole_response_does_not_stop_the_turn(
    monkeypatch: pytest.MonkeyPatch, pattern: str
) -> None:
    _settings(monkeypatch, Settings())
    model = _CutOff(pattern=pattern)
    run = await _run(model, _work_toolset())

    assert run.status is RunStatus.done
    assert len(model.seen) == len(pattern) + 1


async def test_two_cuts_in_a_row_stop_the_turn_even_after_an_earlier_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _settings(monkeypatch, Settings())
    model = _CutOff(pattern="wcwcc")
    run = await _run(model, _work_toolset())

    assert run.status is RunStatus.blocked
    assert run.detail == turn.OUTPUT_LIMIT_DETAIL
    assert len(model.seen) == 5


async def test_an_unreadable_response_is_not_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, Settings(auto_continue_transient_max=2))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))
    invalid = ModelInvalidResponseError("m", "the response could not be parsed")
    run = await _run(_raises_first(invalid), _work_toolset())
    assert run.status is RunStatus.error
    assert not bodies_of(run, LimitNotice)
