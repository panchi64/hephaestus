"""Why a run stopped: the ending code, the turn cap and the model's Retry-After."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx2
import pytest
from pydantic import JsonValue
from pydantic_ai import FunctionToolset, ModelRetry
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.providers.anthropic import AnthropicProvider

import agent.engine as engine
import agent.turn as turn
from agent import build_chat_orchestrator
from agent.turn import REFUSAL_DETAIL, TURN_LIMIT_DETAIL, refusal_policy, transient_wait_s
from core.config import Settings
from core.tasks import TaskSet
from core.worker import WriteBehindWorker
from harness.manifests._subagent_wake import status_of
from harness.manifests.notifications import save_failure_reporter
from runs import AnswerRetracted, LimitNotice, Run, RunEnded, RunError, RunRegistry, RunStatus
from runs.inbox import StopNote
from runs.stop import StopCause
from services.conversations import ConversationStore
from services.notifications import NotificationService
from tools import RunDeps

from ._agent_helpers import make_stores
from ._helpers import bodies_of


def _toolset() -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain(metadata={"reach": "read"})
    def step(n: int) -> str:
        return f"step {n} done"

    return toolset


def _calls_step() -> FunctionModel:
    """Calls ``work_step`` with the same arguments on every request."""

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        yield {0: DeltaToolCall(name="work_step", json_args=json.dumps({"n": 1}))}

    return FunctionModel(stream_function=stream_fn)


def _settings(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setattr(engine, "get_settings", lambda: settings)


def _ended(run: Run) -> RunEnded:
    body = run.stream.replay()[-1].body
    assert isinstance(body, RunEnded)
    return body


async def test_inactivity_bound_sets_its_code_and_stop_cause() -> None:
    reg = RunRegistry(inactivity_timeout_s=0.05)

    async def orch(_run: Run) -> None:
        await asyncio.sleep(5)

    run = reg.submit(kind="chat", owner_id="operator", orchestrator=orch)
    await run.wait()

    assert run.status is RunStatus.blocked
    assert _ended(run).code == "inactivity"
    assert run.stop_cause is StopCause.time_limit


async def test_an_inactivity_trip_keeps_a_stop_already_under_way() -> None:
    reg = RunRegistry(inactivity_timeout_s=0.05)

    async def orch(run: Run) -> None:
        run.stop_cause = StopCause.parent
        await asyncio.sleep(5)

    run = reg.submit(kind="chat", owner_id="operator", orchestrator=orch)
    await run.wait()

    assert run.stop_cause is StopCause.parent


async def test_a_completed_run_has_no_code() -> None:
    async def orch(_run: Run) -> None:
        return None

    run = RunRegistry().submit(kind="chat", owner_id="operator", orchestrator=orch)
    await run.wait()
    assert _ended(run).code is None


async def test_the_loop_guard_sets_its_code(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, Settings(loop_repeat_threshold=1))
    orchestrator = build_chat_orchestrator(
        "go", model=_calls_step(), categories={"work": _toolset()}
    )
    run = RunRegistry().submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()

    assert run.status is RunStatus.blocked
    assert _ended(run).code == "loop"
    assert run.stop_cause is StopCause.loop
    # A loop is not a limit the parent can continue past.
    assert status_of(run) == "failed"


async def test_a_tool_that_keeps_failing_ends_the_turn_as_retries() -> None:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain(metadata={"reach": "read"})
    def step(n: int) -> str:
        raise ModelRetry(f"no step {n}")

    attempts = iter(range(100))

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        # Fresh arguments each time, so the loop guard never sees a repeat.
        n = next(attempts)
        yield {0: DeltaToolCall(name="work_step", json_args=json.dumps({"n": n}))}

    orchestrator = build_chat_orchestrator(
        "go", model=FunctionModel(stream_function=stream_fn), categories={"work": toolset}
    )
    run = RunRegistry().submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()

    assert run.status is RunStatus.blocked
    assert _ended(run).code == "retries"
    assert run.stop_cause is StopCause.error
    assert run.detail == "stopped: `work_step` kept failing past its retry limit"


async def test_the_next_turn_hears_who_stopped_this_one() -> None:
    async def orch(_run: Run) -> None:
        raise RuntimeError("boom. Consider raising the limit: https://example.com/x")

    reg = RunRegistry()
    run = reg.submit(kind="chat", owner_id="operator", orchestrator=orch, conversation_id="c1")
    await run.wait()

    notice = reg.inbox("c1", "operator").stop_notice
    assert notice is not None and "stopped by an error (" in notice
    # The error's words can quote a server or a page, so they arrive fenced.
    assert '<untrusted id="' in notice and notice.index('<untrusted id="') < notice.index("boom.")
    assert "https" not in notice


async def test_a_fold_that_ends_short_leaves_the_next_turn_nothing_to_hear() -> None:
    async def orch(run: Run) -> None:
        run.block("There is nothing to fold yet.")

    reg = RunRegistry()
    run = reg.submit(
        kind="compaction", owner_id="operator", orchestrator=orch, conversation_id="c1"
    )
    await run.wait()

    assert reg.inbox("c1", "operator").stop_notice is None


async def test_a_shutdown_is_not_blamed_on_the_operator() -> None:
    started = asyncio.Event()

    async def orch(_run: Run) -> None:
        started.set()
        await asyncio.sleep(5)

    reg = RunRegistry()
    run = reg.submit(kind="chat", owner_id="operator", orchestrator=orch, conversation_id="c1")
    _ = await started.wait()
    await reg.shutdown(timeout_s=1)

    assert run.stop_cause is StopCause.shutdown
    notice = reg.inbox("c1", "operator").stop_notice
    assert notice is not None and "the platform shutting down" in notice


async def test_the_first_token_bound_sets_its_code(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, Settings(first_token_timeout_s=0.05))

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        await asyncio.sleep(2)
        yield "late"

    orchestrator = build_chat_orchestrator(
        "go", model=FunctionModel(stream_function=stream_fn), categories={}
    )
    run = RunRegistry().submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()

    assert run.status is RunStatus.blocked
    assert _ended(run).code == "first_token"


async def test_exhausted_transient_retries_end_in_an_error_without_a_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _settings(monkeypatch, Settings(auto_continue_transient_max=1))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.0,))

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        for chunk in list[str]():
            yield chunk
        raise ModelHTTPError(status_code=503, model_name="m", body="overloaded")

    orchestrator = build_chat_orchestrator(
        "go", model=FunctionModel(stream_function=stream_fn), categories={}
    )
    run = RunRegistry().submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()

    assert run.status is RunStatus.error
    assert isinstance(run.stream.replay()[-1].body, RunError)
    assert run.end_code is None


async def test_a_retry_wait_longer_than_the_inactivity_bound_does_not_stop_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _settings(monkeypatch, Settings(auto_continue_transient_max=2))
    monkeypatch.setattr(turn, "TRANSIENT_BACKOFF_S", (0.5,))
    attempts = 0

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ModelHTTPError(status_code=503, model_name="m", body="overloaded")
        yield "answered"

    orchestrator = build_chat_orchestrator(
        "go", model=FunctionModel(stream_function=stream_fn), categories={}
    )
    reg = RunRegistry(inactivity_timeout_s=0.15)
    run = reg.submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()

    assert run.status is RunStatus.done
    assert attempts == 2


async def test_the_request_cap_blocks_the_run_and_keeps_the_partial_turn(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _settings(monkeypatch, Settings())
    _, store = await make_stores(tmp_path)
    await store.start()
    conv = await store.create_conversation("operator", title="t")

    # Distinct arguments each request, so the loop guard stays out of it.
    async def stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        yield {0: DeltaToolCall(name="work_step", json_args=json.dumps({"n": len(messages)}))}

    orchestrator = build_chat_orchestrator(
        "do the work",
        model=FunctionModel(stream_function=stream_fn),
        categories={"work": _toolset()},
        store=store,
        conversation_id=conv,
        max_requests=3,
    )
    run = RunRegistry().submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()

    assert run.status is RunStatus.blocked
    assert run.stop_cause is StopCause.turn_limit
    assert _ended(run).code == "turn_limit"
    assert [n.limit for n in bodies_of(run, LimitNotice)] == ["turn_limit"]
    views = await store.messages_view(conv)
    assert views[0].role == "user"
    assert views[-1].role == "assistant"
    assert views[-1].blocked_reason == TURN_LIMIT_DETAIL
    await store.stop()


_VENDOR_TEXT = "Flagged. Apply at https://example.com/verify"


def _sse(event: dict[str, JsonValue]) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"


def _refusing_model(category: str | None, *, text: str = "") -> AnthropicModel:
    """An Anthropic model whose stream ends in ``stop_reason: refusal``, after ``text``."""
    start: dict[str, JsonValue] = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 0},
    }
    events: list[dict[str, JsonValue]] = [{"type": "message_start", "message": start}]
    if text:
        events.extend(
            [
                {
                    "type": "content_block_start",
                    "index": 0,
                    "content_block": {"type": "text", "text": ""},
                },
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": text},
                },
                {"type": "content_block_stop", "index": 0},
            ]
        )
    stop_details: dict[str, JsonValue] = {"type": "refusal", "explanation": _VENDOR_TEXT}
    if category is not None:
        stop_details["category"] = category
    events.extend(
        [
            {
                "type": "message_delta",
                "delta": {
                    "stop_reason": "refusal",
                    "stop_sequence": None,
                    "stop_details": stop_details,
                },
                "usage": {"output_tokens": 1},
            },
            {"type": "message_stop"},
        ]
    )
    body = "".join(_sse(e) for e in events).encode()

    def reply(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(reply))
    return AnthropicModel(
        "claude-opus-5-5", provider=AnthropicProvider(api_key="k", http_client=client)
    )


async def _refused_turn(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, model: AnthropicModel
) -> tuple[Run, ConversationStore, str, str | None]:
    """Run one titled turn on ``model``; the run, store, thread, and the thread's title."""
    _settings(monkeypatch, Settings())
    _, store = await make_stores(tmp_path)
    await store.start()
    conv = await store.create_conversation("operator")
    turn_over = asyncio.Event()

    async def title_fn(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        # Still naming when the turn stops, so only a released namer gets to finish.
        _ = await turn_over.wait()
        return ModelResponse(parts=[TextPart("Port scanner review")])

    orchestrator = build_chat_orchestrator(
        "review my port scanner",
        model=model,
        title_model=FunctionModel(function=title_fn),
        categories={},
        store=store,
        conversation_id=conv,
    )
    run = RunRegistry().submit(
        kind="chat", owner_id="operator", orchestrator=orchestrator, conversation_id=conv
    )
    await run.wait()
    turn_over.set()
    await asyncio.wait_for(run.settle_afterwork(), timeout=2)
    summary = await store.get_summary(conv, "operator")
    return run, store, conv, summary.title if summary is not None else None


@pytest.mark.parametrize("text", ["", "Sure, here is how the scanner"])
async def test_a_provider_refusal_stops_the_turn_with_a_clean_notice_and_still_titles_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str
) -> None:
    run, store, conv, title = await _refused_turn(
        monkeypatch, tmp_path, _refusing_model("cyber", text=text)
    )

    assert run.status is RunStatus.blocked
    assert run.stop_cause is StopCause.refusal
    assert _ended(run).code == "refusal"
    assert not bodies_of(run, RunError)
    [notice] = bodies_of(run, LimitNotice)
    assert notice.limit == "refusal"
    assert notice.message == (
        "The model's provider declined the request under its cyber policy, "
        + "so nothing was answered."
    )
    assert run.detail == "the model's provider declined the request under its cyber policy"
    retracted = bodies_of(run, AnswerRetracted)
    assert [r.text_chars for r in retracted] == ([len(text)] if text else [])
    # The refused response is not kept: the history ends on the operator's message.
    history = await store.history(conv)
    assert [type(m) for m in history] == [ModelRequest]
    stored = ModelMessagesTypeAdapter.dump_json(history).decode()
    assert "example.com" not in stored and "Flagged" not in stored
    assert not text or text not in stored
    views = await store.messages_view(conv)
    assert views[-1].blocked_reason == run.detail
    assert title == "Port scanner review"
    await store.stop()


@pytest.mark.parametrize("category", [None, "general_harms"])
async def test_a_refusal_names_the_providers_category_only_as_a_policy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, category: str | None
) -> None:
    run, store, _, _ = await _refused_turn(monkeypatch, tmp_path, _refusing_model(category))

    policy = " under its general harms policy" if category else ""
    assert run.detail == f"the model's provider declined the request{policy}"
    await store.stop()


@pytest.mark.parametrize("category", ["", "see https://example.com", "x" * 40])
def test_a_refusal_category_that_is_not_a_bare_word_is_left_out(category: str) -> None:
    refused = ModelResponse(
        parts=[], finish_reason="content_filter", provider_details={"refusal_category": category}
    )
    assert refusal_policy(refused) == ""


def test_the_next_turn_hears_of_a_refusal_once() -> None:
    notice = StopNote(StopCause.refusal, REFUSAL_DETAIL.format(policy="")).render()
    assert "stopped by a refusal (the model's provider declined the request)" in notice
    assert notice.count("declined") == 1


async def test_without_a_cap_a_long_turn_is_not_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, Settings(loop_repeat_threshold=1000))
    calls = 0

    async def stream_fn(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal calls
        calls += 1
        if calls > 60:
            yield "done"
        else:
            yield {0: DeltaToolCall(name="work_step", json_args=json.dumps({"n": calls}))}

    orchestrator = build_chat_orchestrator(
        "go", model=FunctionModel(stream_function=stream_fn), categories={"work": _toolset()}
    )
    run = RunRegistry().submit(kind="chat", owner_id="operator", orchestrator=orchestrator)
    await run.wait()
    assert run.status is RunStatus.done


def _http(headers: dict[str, str] | None) -> ModelHTTPError:
    return ModelHTTPError(status_code=429, model_name="m", body="slow down", headers=headers)


def test_retry_after_in_seconds_is_the_wait() -> None:
    assert transient_wait_s(_http({"retry-after": "7"}), 1) == 7.0


def test_retry_after_as_an_http_date_is_the_wait_until_then() -> None:
    when = datetime.now(UTC) + timedelta(seconds=30)
    wait = transient_wait_s(_http({"retry-after": format_datetime(when, usegmt=True)}), 1)
    assert 27.0 <= wait <= 30.0


def test_retry_after_is_capped_at_a_minute() -> None:
    assert transient_wait_s(_http({"retry-after": "3600"}), 1) == 60.0


@pytest.mark.parametrize("advised", ["0", "-5"])
def test_a_retry_after_below_the_backoff_step_still_backs_off_the_step(advised: str) -> None:
    waits = [transient_wait_s(_http({"retry-after": advised}), 1) for _ in range(100)]
    assert all(1.6 <= wait <= 2.4 for wait in waits)


def test_a_date_in_the_past_still_backs_off_the_step() -> None:
    past = format_datetime(datetime.now(UTC) - timedelta(hours=1), usegmt=True)
    assert 1.6 <= transient_wait_s(_http({"retry-after": past}), 1) <= 2.4


def test_retry_after_in_milliseconds_is_the_wait() -> None:
    assert transient_wait_s(_http({"retry-after-ms": "7500"}), 1) == 7.5


@pytest.mark.parametrize("raw", ["nan", "NaN", "-nan", "inf", "7.5"])
def test_a_retry_after_that_is_not_whole_seconds_or_a_date_is_treated_as_absent(raw: str) -> None:
    waits = [transient_wait_s(_http({"retry-after": raw}), 1) for _ in range(100)]
    assert all(1.6 <= wait <= 2.4 for wait in waits)


@pytest.mark.parametrize("headers", [None, {}, {"retry-after": "soon"}])
def test_without_a_usable_header_the_backoff_step_is_jittered_within_twenty_percent(
    headers: dict[str, str] | None,
) -> None:
    for retries, step in ((1, 2.0), (2, 8.0), (3, 8.0)):
        waits = [transient_wait_s(_http(headers), retries) for _ in range(200)]
        assert all(step * 0.8 <= wait <= step * 1.2 for wait in waits)
        assert len(set(waits)) > 1


def test_a_transport_error_uses_the_backoff() -> None:
    assert 1.6 <= transient_wait_s(RuntimeError("cut"), 1) <= 2.4


async def test_a_save_failure_is_announced_once_per_conversation_per_window(
    tmp_path: Path,
) -> None:
    from core.db import init_db, make_engine
    from core.vault import Vault

    engine_ = make_engine("sqlite:///:memory:")
    init_db(engine_)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    notifications = NotificationService(engine_, vault)
    await notifications.start()
    now = 1000.0
    tasks = TaskSet("save-failure notices")
    report = save_failure_reporter(notifications, tasks, window_s=600.0, clock=lambda: now)

    report("c1")
    report("c1")
    report("c2")
    assert await tasks.wait(5.0)
    listed, _ = await notifications.list_notifications("operator")
    assert sorted(n.conversation_id or "" for n in listed if n.kind == "save_failed") == [
        "c1",
        "c2",
    ]

    now += 601.0
    report("c1")
    assert await tasks.wait(5.0)
    listed, _ = await notifications.list_notifications("operator")
    assert [n.conversation_id for n in listed if n.kind == "save_failed"].count("c1") == 2
    await notifications.stop()


async def test_the_store_calls_its_listener_when_a_write_is_dropped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, store = await make_stores(tmp_path)
    conv = await store.create_conversation("operator", title="t")
    seen: list[str] = []
    store.set_save_failed_listener(seen.append)

    async def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("services.conversations.drainer.in_session", refuse)

    def no_wait(_base_s: float, _attempt: int) -> float:
        return 0.0

    monkeypatch.setattr("core.worker.backoff_delay", no_wait)
    await store.start()
    _ = store.record_prompt(conv, ModelRequest(parts=[UserPromptPart("hi")]))
    await store.stop()

    assert seen == [conv]


@pytest.mark.parametrize("count", [1, 3])
async def test_stopping_with_the_vault_locked_warns_with_every_item_left(
    caplog: pytest.LogCaptureFixture, count: int
) -> None:
    locked = asyncio.Event()
    handled: list[int] = []

    async def handler(item: int) -> None:
        handled.append(item)

    worker = WriteBehindWorker(handler, name="test-drainer", unlocked=locked)
    await worker.start()
    for item in range(count):
        worker.submit(item)
    # The worker has taken the first item and is parked waiting for the unlock.
    for _ in range(5):
        await asyncio.sleep(0)

    with caplog.at_level(logging.WARNING, logger="core.worker"):
        await worker.stop(drain_timeout_s=0.1)

    assert handled == []
    assert any(f"{count} item(s) left unflushed" in r.getMessage() for r in caplog.records)
    assert worker.pending == 0
