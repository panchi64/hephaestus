"""Talos's character prompt is in the request body every provider sends, on every turn."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx2
from pydantic import JsonValue, TypeAdapter
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider

from agent import build_chat_orchestrator
from core.db import init_db, make_engine
from core.vault import Vault
from runs import RunRegistry, RunStatus
from services.conversations import ConversationStore

#: The character block's opening, which a stripped or rewritten system prompt loses.
_VOICE = "You speak like JARVIS in the Iron Man films"

_ANTHROPIC_STREAM: list[dict[str, JsonValue]] = [
    {
        "type": "message_start",
        "message": {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 0},
        },
    },
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
    {"type": "content_block_stop", "index": 0},
    {
        "type": "message_delta",
        "delta": {"stop_reason": "end_turn", "stop_sequence": None},
        "usage": {"output_tokens": 1},
    },
    {"type": "message_stop"},
]

_OPENAI_STREAM: list[dict[str, JsonValue]] = [
    {
        "id": "c1",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "delta": {"role": "assistant", "content": "ok"}}],
    },
    {
        "id": "c1",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
    },
]


def _anthropic(bodies: list[str]) -> Model:
    def reply(request: httpx2.Request) -> httpx2.Response:
        bodies.append(request.content.decode())
        events = "".join(
            f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in _ANTHROPIC_STREAM
        )
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=events.encode()
        )

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(reply))
    return AnthropicModel(
        "claude-opus-5-5", provider=AnthropicProvider(api_key="k", http_client=client)
    )


def _openai(bodies: list[str]) -> Model:
    def reply(request: httpx2.Request) -> httpx2.Response:
        bodies.append(request.content.decode())
        events = "".join(f"data: {json.dumps(e)}\n\n" for e in _OPENAI_STREAM) + "data: [DONE]\n\n"
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=events.encode()
        )

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(reply))
    provider = OpenAIProvider(base_url="http://local/v1", api_key="k", http_client=client)
    profile = OpenAIModelProfile(openai_chat_supports_multiple_system_messages=False)
    return OpenAIChatModel("m", provider=provider, profile=profile)


async def _two_turns(tmp_path: Path, make: Callable[[list[str]], Model]) -> list[str]:
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    store = ConversationStore(engine, vault)
    await store.start()
    conv = await store.create_conversation("operator")
    registry = RunRegistry()
    bodies: list[str] = []
    for prompt in ("hello", "and again"):
        orchestrator = build_chat_orchestrator(
            prompt, model=make(bodies), categories={}, store=store, conversation_id=conv
        )
        run = registry.submit(
            kind="chat", owner_id="operator", orchestrator=orchestrator, conversation_id=conv
        )
        await run.wait()
        assert run.status is RunStatus.done
    await store.stop()
    return bodies


_BODY = TypeAdapter(dict[str, JsonValue])


async def test_anthropic_requests_carry_the_voice_on_every_turn(tmp_path: Path):
    bodies = await _two_turns(tmp_path, _anthropic)
    assert len(bodies) == 2
    for body in bodies:
        assert body.count(_VOICE) == 1
        assert _VOICE in json.dumps(_BODY.validate_json(body)["system"])


async def test_openai_compatible_requests_carry_the_voice_on_every_turn(tmp_path: Path):
    bodies = await _two_turns(tmp_path, _openai)
    assert len(bodies) == 2
    for body in bodies:
        messages = _BODY.validate_json(body)["messages"]
        assert isinstance(messages, list) and isinstance(messages[0], dict)
        assert messages[0]["role"] in {"system", "developer"}
        assert _VOICE in json.dumps(messages[0])
        assert body.count(_VOICE) == 1
