"""A turn stopped mid-response keeps what it had written, and the thread still replays.

Each stop is followed by a cold reload of the thread and another turn on it, because a
partial response that reads well can still be one the next request can't carry.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path

import httpx2
import pytest
from pydantic import JsonValue
from pydantic_ai import FunctionToolset, ToolApproved
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ModelResponsePart,
    NativeToolCallPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaThinkingCalls,
    DeltaThinkingPart,
    DeltaToolCall,
    DeltaToolCalls,
    FunctionModel,
)
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.toolsets import AbstractToolset

import agent.engine as engine
import agent.turn as turn
from agent import ParkedTurn, build_chat_orchestrator, build_resume_orchestrator
from agent.history import stopped_history
from core.config import Settings
from core.vault import Vault
from runs import AnswerRetracted, Run, RunRegistry, RunStatus
from runs.stop import StopCause
from services.conversations import ConversationStore
from tools import RunDeps

from ._agent_helpers import make_stores
from ._helpers import bodies_of
from ._json import arr, obj, parse_json

_CANCELLED = "cancelled by the operator"
_HALF = "The first half of the answer"

type Chunk = str | DeltaToolCalls | DeltaThinkingCalls

_THINKS: Chunk = {0: DeltaThinkingPart(content="Let me work it out")}
_OPENS_A_CALL: Chunk = {1: DeltaToolCall(name="work_step", json_args='{"n": ', tool_call_id="cut")}
_CALLS_STEP: Chunk = {0: DeltaToolCall(name="work_step", json_args='{"n": 1}', tool_call_id="ran")}


def _toolset(**metadata: str) -> dict[str, AbstractToolset[RunDeps]]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain(metadata=metadata or {"reach": "read"})
    def step(n: int) -> str:
        return f"step {n} done"

    return {"work": toolset}


class _Cut:
    """A model that streams one list of chunks per request, then hangs or raises on the last."""

    def __init__(self, *requests: Sequence[Chunk], error: Exception | None = None) -> None:
        self.requests: tuple[Sequence[Chunk], ...] = requests
        self.error: Exception | None = error
        self.written: asyncio.Event = asyncio.Event()
        self.asked: int = 0

    @property
    def model(self) -> FunctionModel:
        return FunctionModel(stream_function=self._stream)

    async def _stream(
        self, _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[Chunk]:
        chunks = self.requests[min(self.asked, len(self.requests) - 1)]
        self.asked += 1
        for chunk in chunks:
            yield chunk
        if self.asked < len(self.requests):
            return
        self.written.set()
        if self.error is not None:
            raise self.error
        _ = await asyncio.Event().wait()


class _Thread:
    """One stored thread, driven turn by turn."""

    def __init__(self, store: ConversationStore, vault_dir: Path, conv: str) -> None:
        self.store: ConversationStore = store
        self.vault_dir: Path = vault_dir
        self.conv: str = conv

    @classmethod
    async def open(cls, tmp_path: Path) -> _Thread:
        _, store = await make_stores(tmp_path)
        await store.start()
        return cls(store, tmp_path, await store.create_conversation("operator"))

    def submit(
        self,
        reg: RunRegistry,
        prompt: str,
        model: Model,
        categories: Mapping[str, AbstractToolset[RunDeps]] | None = None,
    ) -> Run:
        orchestrator = build_chat_orchestrator(
            prompt,
            model=model,
            categories=_toolset() if categories is None else categories,
            store=self.store,
            conversation_id=self.conv,
        )
        return reg.submit(
            kind="chat",
            owner_id="operator",
            orchestrator=orchestrator,
            conversation_id=self.conv,
        )

    async def stop_once_written(
        self, cut: _Cut, categories: Mapping[str, AbstractToolset[RunDeps]] | None = None
    ) -> Run:
        reg = RunRegistry()
        run = self.submit(reg, "the question", cut.model, categories)
        _ = await asyncio.wait_for(cut.written.wait(), 5)
        assert await reg.cancel(run.id, cause=StopCause.operator) is True
        await run.wait()
        assert run.status is RunStatus.cancelled
        return run

    async def reload(self) -> None:
        """Swap the store for a cold one that has only what reached the database."""
        await self.store.stop()
        vault = Vault(self.vault_dir / "keyfile.json")
        _ = await vault.unlock("pw")
        self.store = ConversationStore(self.store.engine, vault)
        await self.store.start()

    async def shown(self) -> list[tuple[str, str, str | None]]:
        return [
            (v.role, v.content, v.blocked_reason) for v in await self.store.messages_view(self.conv)
        ]

    async def next_request(self) -> list[ModelMessage]:
        """Take another turn and return the history its request carried, checked for replay."""
        seen: list[list[ModelMessage]] = []

        async def stream(messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
            seen.append(list(messages))
            yield "carried on"

        run = self.submit(RunRegistry(), "go on", FunctionModel(stream_function=stream))
        await run.wait()
        assert run.status is RunStatus.done
        [messages] = seen
        _assert_replays(messages)
        return messages


def _assert_replays(messages: list[ModelMessage]) -> None:
    for at, message in enumerate(messages):
        if not isinstance(message, ModelResponse):
            continue
        assert message.parts, "an empty response"
        assert message.text or message.tool_calls, "a response of reasoning alone"
        calls = {c.tool_call_id for c in message.tool_calls}
        following = messages[at + 1]
        assert isinstance(following, ModelRequest)
        returned = {p.tool_call_id for p in following.parts if isinstance(p, ToolReturnPart)}
        assert calls == returned, "a tool call without its return"


def _text(messages: Sequence[ModelMessage]) -> list[str]:
    return [m.text for m in messages if isinstance(m, ModelResponse) and m.text]


# --- the operator's stop ----------------------------------------------------------


@pytest.mark.parametrize(
    "chunks",
    [
        pytest.param([_HALF], id="mid-text"),
        pytest.param([_THINKS, _HALF], id="mid-text-after-thinking"),
        pytest.param([_HALF, _OPENS_A_CALL], id="mid-call-arguments"),
        pytest.param(
            [_HALF, {1: DeltaToolCall("work_step", '{"n": 1}', tool_call_id="whole")}],
            id="after-a-finished-call",
        ),
    ],
)
async def test_a_stop_keeps_the_text_already_written(tmp_path: Path, chunks: list[Chunk]) -> None:
    thread = await _Thread.open(tmp_path)
    _ = await thread.stop_once_written(_Cut(chunks))

    kept = [("user", "the question", None), ("assistant", _HALF, _CANCELLED)]
    assert await thread.shown() == kept
    await thread.reload()
    assert await thread.shown() == kept

    messages = await thread.next_request()
    assert _text(messages) == [_HALF]
    assert not any(m.tool_calls for m in messages if isinstance(m, ModelResponse))
    await thread.store.stop()


@pytest.mark.parametrize(
    "chunks",
    [
        pytest.param([], id="before-the-first-token"),
        pytest.param([_THINKS], id="mid-thinking"),
        pytest.param([_OPENS_A_CALL], id="only-call-arguments"),
        pytest.param(["\n\n"], id="blank-text"),
    ],
)
async def test_a_stop_with_nothing_written_marks_the_prompt(
    tmp_path: Path, chunks: list[Chunk]
) -> None:
    thread = await _Thread.open(tmp_path)
    _ = await thread.stop_once_written(_Cut(chunks))

    assert await thread.shown() == [("user", "the question", _CANCELLED)]
    await thread.reload()
    assert await thread.shown() == [("user", "the question", _CANCELLED)]
    assert _text(await thread.next_request()) == []
    await thread.store.stop()


async def test_a_stop_after_a_tool_step_keeps_the_step_and_the_text(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    _ = await thread.stop_once_written(_Cut(["Checking. ", _CALLS_STEP], [_HALF]))

    await thread.reload()
    assert await thread.shown() == [
        ("user", "the question", None),
        ("assistant", f"Checking. {_HALF}", _CANCELLED),
    ]
    messages = await thread.next_request()
    assert _text(messages) == ["Checking. ", _HALF]
    returns = [
        part.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert returns == ["step 1 done"]
    await thread.store.stop()


async def test_a_stop_once_a_response_has_landed_records_it_once(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    running = asyncio.Event()
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain(metadata={"reach": "read"})
    async def step(n: int) -> str:
        running.set()
        _ = await asyncio.Event().wait()
        return str(n)

    reg = RunRegistry()
    cut = _Cut([_HALF, {1: DeltaToolCall("work_step", '{"n": 1}', tool_call_id="ran")}], [])
    run = thread.submit(reg, "the question", cut.model, {"work": toolset})
    _ = await asyncio.wait_for(running.wait(), 5)
    assert await reg.cancel(run.id, cause=StopCause.operator) is True
    await run.wait()

    await thread.reload()
    messages = await thread.next_request()
    assert _text(messages) == [_HALF]
    [response] = [m for m in messages if isinstance(m, ModelResponse)]
    assert [c.tool_call_id for c in response.tool_calls] == ["ran"]
    await thread.store.stop()


async def test_a_stop_in_a_resumed_turn_keeps_the_text(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain(requires_approval=True)
    def step(n: int) -> str:
        return f"step {n} done"

    reg = RunRegistry()
    cut = _Cut([_CALLS_STEP], [_HALF])
    run = thread.submit(reg, "the question", cut.model, {"work": toolset})
    await run.wait()
    parked = run.parked_payload
    assert isinstance(parked, ParkedTurn)
    _ = await reg.resume(
        run.id, build_resume_orchestrator(parked, {"ran": ToolApproved()}, store=thread.store)
    )
    _ = await asyncio.wait_for(cut.written.wait(), 5)
    assert await reg.cancel(run.id, cause=StopCause.operator) is True
    await run.wait()

    await thread.reload()
    assert await thread.shown() == [
        ("user", "the question", None),
        ("assistant", _HALF, _CANCELLED),
    ]
    assert _text(await thread.next_request()) == [_HALF]
    await thread.store.stop()


# --- the other endings ------------------------------------------------------------


async def test_an_inactivity_timeout_keeps_the_text(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    run = thread.submit(RunRegistry(inactivity_timeout_s=0.1), "the question", _Cut([_HALF]).model)
    await run.wait()

    assert run.status is RunStatus.blocked
    await thread.reload()
    assert await thread.shown() == [
        ("user", "the question", None),
        ("assistant", _HALF, "no activity for 1 second"),
    ]
    assert _text(await thread.next_request()) == [_HALF]
    await thread.store.stop()


async def test_an_error_keeps_the_text_and_drops_the_call_it_cut(tmp_path: Path) -> None:
    thread = await _Thread.open(tmp_path)
    cut = _Cut([_HALF, _OPENS_A_CALL], error=RuntimeError("model exploded"))
    run = thread.submit(RunRegistry(), "the question", cut.model)
    await run.wait()

    assert run.status is RunStatus.error
    await thread.reload()
    assert await thread.shown() == [
        ("user", "the question", None),
        ("assistant", _HALF, "an unexpected error stopped this turn (RuntimeError)"),
    ]
    messages = await thread.next_request()
    assert _text(messages) == [_HALF]
    assert not any(m.tool_calls for m in messages if isinstance(m, ModelResponse))
    await thread.store.stop()


def _overloaded() -> ModelHTTPError:
    return ModelHTTPError(status_code=503, model_name="m", body="overloaded")


async def test_exhausted_retries_keep_only_the_last_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "get_settings", lambda: Settings(auto_continue_transient_max=1))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))
    thread = await _Thread.open(tmp_path)
    cut = _Cut([_HALF], error=_overloaded())
    run = thread.submit(RunRegistry(), "the question", cut.model)
    await run.wait()

    assert run.status is RunStatus.error
    assert cut.asked == 2
    await thread.reload()
    assert await thread.shown() == [
        ("user", "the question", None),
        ("assistant", _HALF, "an unexpected error stopped this turn (ModelHTTPError 503)"),
    ]
    assert _text(await thread.next_request()) == [_HALF]
    await thread.store.stop()


async def test_a_stop_while_waiting_to_resend_leaves_out_the_retracted_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "get_settings", lambda: Settings(auto_continue_transient_max=1))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (30.0,))
    thread = await _Thread.open(tmp_path)
    reg = RunRegistry()
    run = thread.submit(reg, "the question", _Cut([_HALF], error=_overloaded()).model)
    async with asyncio.timeout(5):
        while not bodies_of(run, AnswerRetracted):
            await asyncio.sleep(0.01)
    assert await reg.cancel(run.id, cause=StopCause.operator) is True
    await run.wait()

    await thread.reload()
    assert await thread.shown() == [("user", "the question", _CANCELLED)]
    assert _text(await thread.next_request()) == []
    await thread.store.stop()


# --- what the providers are sent --------------------------------------------------


def _capturing(bodies: list[dict[str, JsonValue]]) -> httpx2.AsyncClient:
    """A client that keeps each request body and refuses the request."""

    def reply(request: httpx2.Request) -> httpx2.Response:
        bodies.append(obj(parse_json(request.content)))
        return httpx2.Response(400, json={"error": {"message": "captured", "type": "x"}})

    return httpx2.AsyncClient(transport=httpx2.MockTransport(reply))


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
async def test_the_next_request_to_a_provider_carries_the_partial_answer(
    tmp_path: Path, provider: str
) -> None:
    thread = await _Thread.open(tmp_path)
    _ = await thread.stop_once_written(_Cut([_HALF, _OPENS_A_CALL]))
    await thread.reload()

    bodies: list[dict[str, JsonValue]] = []
    client = _capturing(bodies)
    model = (
        AnthropicModel(
            "claude-opus-5-5", provider=AnthropicProvider(api_key="k", http_client=client)
        )
        if provider == "anthropic"
        else OpenAIChatModel(
            "m", provider=OpenAIProvider(base_url="http://x/v1", api_key="k", http_client=client)
        )
    )
    await thread.submit(RunRegistry(), "go on", model).wait()

    sent = [obj(m) for m in arr(bodies[0]["messages"])]
    turns = [m for m in sent if m["role"] != "system"]
    assert [m["role"] for m in turns] == ["user", "assistant", "user"]
    assert _HALF in json.dumps(turns[1])
    assert "work_step" not in json.dumps(turns)
    await thread.store.stop()


# --- what is kept of a cut response -----------------------------------------------


def _kept(*parts: ModelResponsePart, provider: str | None = None) -> list[ModelResponsePart]:
    prompt = ModelRequest(parts=[UserPromptPart("q")])
    in_flight = ModelResponse(parts=list(parts), provider_name=provider)
    stopped = stopped_history([prompt], in_flight)
    assert stopped[0] is prompt
    return [p for m in stopped[1:] if isinstance(m, ModelResponse) for p in m.parts]


def test_unsigned_reasoning_goes_only_where_a_signature_is_checked() -> None:
    unsigned, signed, text = ThinkingPart("a"), ThinkingPart("b", signature="s"), TextPart("t")
    assert _kept(unsigned, signed, text, provider="anthropic") == [signed, text]
    assert _kept(unsigned, signed, text, provider="openai") == [unsigned, signed, text]


def test_reasoning_with_nothing_after_it_goes() -> None:
    text = TextPart("t")
    assert _kept(text, ThinkingPart("b", signature="s"), ToolCallPart("x", {})) == [text]


def test_a_native_call_without_its_return_goes() -> None:
    text = TextPart("t")
    assert _kept(NativeToolCallPart("web_search", {}, tool_call_id="n"), text) == [text]


def test_a_response_already_in_history_is_not_added_again() -> None:
    history: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart("q")]),
        ModelResponse(parts=[TextPart("t"), ToolCallPart("x", {})]),
    ]
    assert stopped_history(history, ModelResponse(parts=[TextPart("t")])) == history
