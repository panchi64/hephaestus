"""Two runs overlapping on the one shared `external` and `plugins` category instances."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping
from pathlib import Path

import pytest
from pydantic_ai import AbstractToolset, Agent, DeferredToolRequests, ModelMessage, ToolReturnPart
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaToolCall,
    DeltaToolCalls,
    FunctionModel,
    StreamFunctionDef,
)

from agent import stream_agent_run
from core.container import ServiceContainer
from runs import Run, RunStream
from services.plugins import PluginRuntime, PluginSecretStore, PluginStore
from services.plugins.drafts import publish_plugin_draft, review_plugin_draft
from tools import RunDeps, build_agent_toolsets
from tools.external import external_toolset
from tools.plugins import plugins_toolset

from ._plugin_helpers import make_plugin_stores
from .test_external_trust_gate import OWNER, _wired  # pyright: ignore[reportPrivateUsage]
from .test_plugins_tools import _drafted, _Runtime  # pyright: ignore[reportPrivateUsage]


async def _wait(event: asyncio.Event) -> None:
    _ = await asyncio.wait_for(event.wait(), timeout=20)


def _returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]


async def _run(
    categories: Mapping[str, AbstractToolset[RunDeps]],
    caps: ServiceContainer,
    run_id: str,
    stream_fn: StreamFunctionDef,
) -> object:
    """One turn built as `agent/factory.py` builds it: a new Agent over the shared leaves."""
    agent: Agent[RunDeps, DeferredToolRequests | str] = Agent(
        FunctionModel(stream_function=stream_fn),
        deps_type=RunDeps,
        toolsets=build_agent_toolsets(categories),
        output_type=[str, DeferredToolRequests],
    )
    run = Run(id=run_id, kind="chat", owner_id=OWNER, stream=RunStream())
    deps = RunDeps(run=run, owner_id=OWNER, conversation_id=run_id, caps=caps)
    async with agent.iter("go", deps=deps) as agent_run:
        await stream_agent_run(agent_run, run)
        assert agent_run.result is not None
        return agent_run.result.output


async def _overlap(
    categories: Mapping[str, AbstractToolset[RunDeps]],
    caps: ServiceContainer,
    tool_name: str,
    args: dict[str, object],
) -> list[ToolReturnPart]:
    """Run A starts, run B starts beside it, A ends, then B calls ``tool_name``."""
    a_listed, b_listed, a_done = asyncio.Event(), asyncio.Event(), asyncio.Event()
    seen: list[ToolReturnPart] = []

    async def first(_m: list[ModelMessage], _i: AgentInfo) -> AsyncIterator[str]:
        a_listed.set()
        await _wait(b_listed)
        yield "done"

    async def second(
        messages: list[ModelMessage], _i: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        if _returns(messages):
            seen.extend(_returns(messages))
            yield "done"
            return
        b_listed.set()
        await _wait(a_done)
        yield {0: DeltaToolCall(name=tool_name, json_args=json.dumps(args))}

    async def run_a() -> None:
        _ = await _run(categories, caps, "run-a", first)
        a_done.set()

    async def run_b() -> None:
        await _wait(a_listed)
        output = await _run(categories, caps, "run-b", second)
        assert output == "done"

    _ = await asyncio.wait_for(asyncio.gather(run_a(), run_b()), timeout=25)
    return seen


async def test_an_ending_run_leaves_an_overlapping_runs_external_tools_and_connections(
    monkeypatch: pytest.MonkeyPatch,
):
    external, view = await _wired()
    _ = await external.mcp.set_tool_policy(OWNER, view.id, "echo", trusted=True)
    opened: list[MCPToolset[object]] = []
    live = external.mcp.live_toolsets

    async def recording(owner_id: str):
        pairs = await live(owner_id)
        opened.extend(client for _, client in pairs)
        return pairs

    monkeypatch.setattr(external.mcp, "live_toolsets", recording)

    [result] = await _overlap(
        {"external": external_toolset()},
        ServiceContainer.of(external),
        f"external_{view.slug}_echo",
        {"text": "hi"},
    )

    assert result.outcome == "success", result.content
    assert "echo:hi" in str(result.content)
    assert len(opened) == 2
    assert [client.is_running for client in opened] == [False, False]


async def test_an_ending_run_leaves_an_overlapping_runs_plugin_tools(tmp_path: Path):
    store, secrets = await make_plugin_stores(tmp_path)
    drafts = _drafted(tmp_path)
    digest = review_plugin_draft(drafts, "weather").digest
    _ = await publish_plugin_draft(store, drafts, OWNER, "weather", digest)
    runtime = _Runtime()
    caps = ServiceContainer()
    caps.add(store, as_type=PluginStore)
    caps.add(secrets, as_type=PluginSecretStore)
    caps.add(runtime, as_type=PluginRuntime)

    [result] = await _overlap(
        {"plugins": plugins_toolset()}, caps, "plugins_weather_forecast", {"city": "Oslo"}
    )

    assert result.outcome == "success", result.content
    assert [call.tool for call in runtime.calls] == ["forecast"]
