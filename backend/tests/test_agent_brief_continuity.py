"""A spawned agent's brief reads the same on every turn, so no later turn restates it."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCalls, FunctionModel

from routes.deps import app_state
from services.registry import ModelRegistry
from services.subagents import SubagentParent
from services.subagents.briefing import policy_of

from ._helpers import client_app, register_stub_provider, stub_resolution
from .test_subagents_launch import launcher_of, settle_run

OWNER = "operator"
TASK = "look into the parser and say what you find"
BRIEF = "Only ever read the parser."


def _seen(messages: list[ModelMessage], info: AgentInfo) -> str:
    """Every instruction and request text in one model request."""
    texts = [info.instructions or ""]
    for message in messages:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, SystemPromptPart | UserPromptPart):
                    texts.append(str(part.content))
    return "\n".join(texts)


def _install_model(monkeypatch: pytest.MonkeyPatch, requests: list[str]) -> None:
    async def stream_fn(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        seen = _seen(messages, info)
        if BRIEF in seen:
            requests.append(seen)
        yield "ok"

    def titled(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart("ok")])

    register_stub_provider(monkeypatch)

    async def resolve_detailed(self: ModelRegistry, _role: str, **_kwargs: object):
        return await stub_resolution(self, FunctionModel(titled, stream_function=stream_fn))

    monkeypatch.setattr(ModelRegistry, "resolve_detailed", resolve_detailed)


async def _settle(app: FastAPI, conversation_id: str) -> None:
    run = app_state(app).runs.active_run_for(conversation_id, OWNER)
    if run is not None:
        await settle_run(app, run.id)


async def test_an_agent_sharing_its_parents_worktree_is_not_told_it_has_its_own() -> None:
    async with client_app() as (_client, app):
        store = app_state(app).conversations
        root = await store.create_conversation(OWNER, title="root")
        key = f"{root}/s-1"
        parent = await store.create_conversation(OWNER, parent_id=root, workspace_key=key)
        sharing = await store.create_conversation(OWNER, parent_id=parent, workspace_key=key)

        policies = [
            policy_of(bound.workspace_key, shared=bound.shares_workspace)
            for bound in [await store.binding(thread) for thread in (parent, sharing)]
        ]
        assert policies == ["isolated", "shared"]


@pytest.mark.parametrize(
    "extra",
    [{}, {"permission_ceiling": "plan", "can_delegate": True}],
    ids=["plain", "read-only-delegating"],
)
async def test_a_woken_agent_is_not_told_its_brief_changed(
    monkeypatch: pytest.MonkeyPatch, extra: dict[str, object]
) -> None:
    requests: list[str] = []
    _install_model(monkeypatch, requests)
    async with client_app() as (_client, app):
        agent = await app_state(app).agent_store.create(
            OWNER,
            {"name": "reader", "description": "reads", "instructions": BRIEF, **extra},
            published=True,
        )
        root = await app_state(app).conversations.create_conversation(OWNER, title="root")
        started = await launcher_of(app).launch(
            OWNER, agent, TASK, handle="reader", parent=SubagentParent(conversation_id=root)
        )
        await settle_run(app, started.run_id)
        await _settle(app, root)
        first = len(requests)

        _ = await launcher_of(app).message(OWNER, root, "reader", "one more thing")
        await _settle(app, started.conversation_id)
        await _settle(app, root)

        woken = requests[first:]
        assert first and woken
        for seen in woken:
            assert "withdrawn" not in seen
            assert seen.count(BRIEF) == 1
