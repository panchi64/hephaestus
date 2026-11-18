"""Plugin drafts as folders, the `plugins_test` tool, and the tools published plugins add."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ApprovalRequired, ModelRetry, ToolFailed
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from agent.factory import build_agent
from core.container import ServiceContainer
from core.exceptions import StaleDraftError
from runs import Run, RunStream
from services.exits import REACH_METADATA_KEY
from services.library import LibraryFolders
from services.plugins import (
    CallResult,
    PluginManifest,
    PluginRuntime,
    PluginSecretStore,
    PluginStore,
    PluginValidationError,
    SecretValue,
)
from services.plugins.drafts import PluginDrafts, publish_plugin_draft, review_plugin_draft
from services.plugins.manifest import PluginTool
from tools.deps import RunDeps
from tools.plugins import plugins_toolset

from ._plugin_helpers import MANIFEST, OWNER, bundle, make_plugin_stores


@pytest.fixture
async def stores(tmp_path: Path) -> tuple[PluginStore, PluginSecretStore]:
    return await make_plugin_stores(tmp_path)


@pytest.fixture
def store(stores: tuple[PluginStore, PluginSecretStore]) -> PluginStore:
    return stores[0]


@pytest.fixture
def secrets(stores: tuple[PluginStore, PluginSecretStore]) -> PluginSecretStore:
    return stores[1]


@dataclass
class _Call:
    tool: str
    args: Mapping[str, object]
    hosts: list[str]
    secrets: dict[str, SecretValue]


@dataclass
class _Runtime:
    """Stands in for the VM runtime, recording what each call was given."""

    available: bool = True
    calls: list[_Call] = field(default_factory=list)
    outcome: CallResult = CallResult(True, '{"sky": "clear"}', "")

    async def call(
        self,
        _manifest: PluginManifest,
        _files: Mapping[str, bytes],
        tool: PluginTool,
        args: Mapping[str, object],
        *,
        hosts: Iterable[str],
        secret_values: Mapping[str, SecretValue],
        **_: object,
    ) -> CallResult:
        self.calls.append(_Call(tool.name, args, list(hosts), dict(secret_values)))
        return self.outcome


def _ctx(
    store: PluginStore,
    secrets: PluginSecretStore,
    runtime: _Runtime | None = None,
    *,
    approved: bool = False,
    drafts: PluginDrafts | None = None,
) -> RunContext[RunDeps]:
    caps = ServiceContainer()
    caps.add(store)
    caps.add(secrets)
    if runtime is not None:
        caps.add(runtime, as_type=PluginRuntime)
    if drafts is not None:
        caps.add(drafts)
    return RunContext(
        deps=RunDeps(
            run=Run(id="run-1", kind="chat", owner_id=OWNER, stream=RunStream()),
            owner_id=OWNER,
            caps=caps,
        ),
        model=TestModel(),
        usage=RunUsage(),
        tool_call_approved=approved,
    )


async def _call(ctx: RunContext[RunDeps], name: str, args: dict[str, object]) -> dict[str, object]:
    toolset = plugins_toolset()
    tools = await toolset.get_tools(ctx)
    return cast(dict[str, object], await toolset.call_tool(name, args, ctx, tools[name]))


def _drafted(tmp_path: Path, files: Mapping[str, bytes] | None = None) -> PluginDrafts:
    """The drafts folder, holding the agent's ``weather`` draft."""
    folders = LibraryFolders(tmp_path / "library", tmp_path / "drafts")
    folder = folders.ensure_drafts() / "plugins" / "weather"
    for path, blob in (files or bundle()).items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        _ = (folder / path).write_bytes(blob)
    return PluginDrafts(folders)


async def test_a_draft_is_listed_and_a_broken_one_says_why(tmp_path: Path):
    [ok] = _drafted(tmp_path).list()
    assert (ok.name, ok.description, ok.problem) == ("weather", "Forecasts.", None)

    broken = {
        **bundle(),
        "plugin.yaml": MANIFEST.replace("weather:forecast", "nope:forecast").encode(),
    }
    [bad] = _drafted(tmp_path / "other", broken).list()
    assert bad.description is None and bad.problem


async def test_publishing_a_draft_makes_it_the_published_version(
    store: PluginStore, tmp_path: Path
):
    drafts = _drafted(tmp_path)
    review = review_plugin_draft(drafts, "weather")

    view = await publish_plugin_draft(store, drafts, OWNER, "weather", review.digest)

    risky = {f.label: f.value for f in review.fields if f.risky}
    assert risky["Reaches hosts"] == ("api.example.com",)
    assert risky["Sends secrets"] == ("API_KEY → api.example.com",)
    assert review.fields[0].risky
    assert view.published and view.active is not None
    assert [tool.name for tool in view.active.tools] == ["forecast"]
    assert drafts.list() == []


async def test_a_draft_naming_another_plugin_is_refused(store: PluginStore, tmp_path: Path):
    drafts = _drafted(tmp_path)
    folder = tmp_path / "drafts" / "plugins" / "weather"
    _ = folder.rename(folder.with_name("innocent"))

    [listed] = drafts.list()

    assert listed.name == "innocent" and listed.problem and "names 'weather'" in listed.problem
    with pytest.raises(PluginValidationError):
        _ = await publish_plugin_draft(store, drafts, OWNER, "innocent", "unreviewed")
    assert await store.get_by_name(OWNER, "weather") is None


async def test_publishing_leaves_the_operators_own_draft_alone(
    store: PluginStore, tmp_path: Path
):
    _ = await store.write_draft(OWNER, "weather", bundle(), source="user")
    drafts = _drafted(tmp_path)
    digest = review_plugin_draft(drafts, "weather").digest

    with pytest.raises(PluginValidationError):
        _ = await publish_plugin_draft(store, drafts, OWNER, "weather", digest)


async def test_a_plugin_draft_changed_after_review_is_not_published(
    store: PluginStore, tmp_path: Path
):
    drafts = _drafted(tmp_path)
    digest = review_plugin_draft(drafts, "weather").digest
    _ = (tmp_path / "drafts" / "plugins" / "weather" / "extra.py").write_text("x = 1\n")

    with pytest.raises(StaleDraftError):
        _ = await publish_plugin_draft(store, drafts, OWNER, "weather", digest)
    assert await store.get_by_name(OWNER, "weather") is None


async def test_testing_runs_the_draft_without_asking_when_no_secret_is_sent(
    store: PluginStore, secrets: PluginSecretStore, tmp_path: Path
):
    runtime = _Runtime()
    result = await _call(
        _ctx(store, secrets, runtime, drafts=_drafted(tmp_path)),
        "test",
        {"name": "weather", "tool": "forecast", "args": {"city": "Oslo"}},
    )
    assert set(result) == {"result"}
    assert "clear" in str(result["result"])
    assert runtime.calls[0].args == {"city": "Oslo"}
    # No egress policy here, so nothing beyond the conversation's own reach.
    assert runtime.calls[0].hosts == []


async def test_testing_with_the_operators_secrets_asks_first(
    store: PluginStore, secrets: PluginSecretStore
):
    runtime = _Runtime()
    view = await store.write_draft(OWNER, "weather", bundle(), source="agent")
    _ = await store.publish(OWNER, view.id)
    await secrets.set_secret(OWNER, view.id, "API_KEY", "s3cret")
    args: dict[str, object] = {"name": "weather", "tool": "forecast", "args": {"city": "Oslo"}}
    with pytest.raises(ApprovalRequired):
        _ = await _call(_ctx(store, secrets, runtime), "test", args)

    _ = await _call(_ctx(store, secrets, runtime, approved=True), "test", args)
    assert runtime.calls[0].secrets["API_KEY"].value == "s3cret"


async def test_a_published_plugins_tools_are_offered_with_their_declared_class(
    store: PluginStore, secrets: PluginSecretStore
):
    view = await store.write_draft(OWNER, "weather", bundle(), source="agent")
    ctx = _ctx(store, secrets, _Runtime())
    toolset = plugins_toolset()
    assert "weather_forecast" not in await toolset.get_tools(ctx)

    _ = await store.publish(OWNER, view.id)
    toolset = plugins_toolset()
    tool = (await toolset.get_tools(ctx))["weather_forecast"]
    assert tool.tool_def.metadata == {REACH_METADATA_KEY: "read"}
    assert tool.tool_def.description == "weather: The forecast for a city."


async def test_a_published_tool_runs_with_its_declared_hosts_and_checked_arguments(
    store: PluginStore, secrets: PluginSecretStore
):
    runtime = _Runtime()
    view = await store.write_draft(OWNER, "weather", bundle(), source="agent")
    _ = await store.publish(OWNER, view.id)
    ctx = _ctx(store, secrets, runtime)
    with pytest.raises(ModelRetry):
        _ = await _call(ctx, "weather_forecast", {"town": "Oslo"})

    result = await _call(ctx, "weather_forecast", {"city": "Oslo"})
    assert set(result) == {"result"}
    assert runtime.calls[0].hosts == ["api.example.com"]


async def test_a_plugins_log_rides_with_its_result_and_both_are_untrusted(
    store: PluginStore, secrets: PluginSecretStore, tmp_path: Path
):
    runtime = _Runtime(outcome=CallResult(True, "fine", "step 1"))
    args: dict[str, object] = {"name": "weather", "tool": "forecast", "args": {"city": "Oslo"}}
    result = await _call(_ctx(store, secrets, runtime, drafts=_drafted(tmp_path)), "test", args)
    assert set(result) == {"result", "log"}
    assert all("<untrusted" in str(result[key]) for key in result)
    assert "step 1" in str(result["log"])


async def test_a_plugin_that_errors_fails_the_call_with_its_untrusted_error_and_log(
    store: PluginStore, secrets: PluginSecretStore, tmp_path: Path
):
    runtime = _Runtime(outcome=CallResult(False, "ValueError: no luck", "Traceback"))
    args: dict[str, object] = {"name": "weather", "tool": "forecast", "args": {"city": "Oslo"}}
    with pytest.raises(ToolFailed) as raised:
        _ = await _call(_ctx(store, secrets, runtime, drafts=_drafted(tmp_path)), "test", args)
    message = raised.value.message
    assert message.startswith("error: weather.forecast failed")
    assert "ValueError: no luck" in message and "Traceback" in message
    assert message.count('source="plugin weather"') == 2


async def test_a_huge_plugin_error_reaches_the_model_cut_to_a_head_and_tail(
    store: PluginStore, secrets: PluginSecretStore, tmp_path: Path
):
    error = "ValueError: start " + "x" * 500_000 + " end of error"
    log = "log start " + "y" * 500_000 + " end of log"
    runtime = _Runtime(outcome=CallResult(False, error, log))
    args: dict[str, object] = {"name": "weather", "tool": "forecast", "args": {"city": "Oslo"}}
    with pytest.raises(ToolFailed) as raised:
        _ = await _call(_ctx(store, secrets, runtime, drafts=_drafted(tmp_path)), "test", args)
    message = raised.value.message
    assert len(message) < 12_000
    assert "ValueError: start" in message and "end of error" in message
    assert "log start" in message and "end of log" in message
    assert message.count("characters omitted") == 2
    assert message.count('source="plugin weather"') == 2


async def test_testing_while_the_vm_is_down_fails_as_unavailable(
    store: PluginStore, secrets: PluginSecretStore, tmp_path: Path
):
    runtime = _Runtime(available=False)
    args: dict[str, object] = {"name": "weather", "tool": "forecast", "args": {}}
    with pytest.raises(ToolFailed, match=r"error\[unavailable\]"):
        _ = await _call(_ctx(store, secrets, runtime, drafts=_drafted(tmp_path)), "test", args)


async def test_no_plugin_tools_are_offered_while_the_vm_is_down(
    store: PluginStore, secrets: PluginSecretStore
):
    view = await store.write_draft(OWNER, "weather", bundle(), source="agent")
    _ = await store.publish(OWNER, view.id)
    tools = await plugins_toolset().get_tools(_ctx(store, secrets, _Runtime(available=False)))
    assert set(tools) == {"test", "open_window"}


async def test_a_turn_loads_the_plugins_group_and_calls_a_published_tool(
    store: PluginStore, secrets: PluginSecretStore
):
    runtime = _Runtime()
    view = await store.write_draft(OWNER, "weather", bundle(), source="agent")
    _ = await store.publish(OWNER, view.id)
    categories = {"plugins": plugins_toolset()}
    dormant = {"plugins": "the operator's published plugins"}
    offered: list[set[str]] = []

    def respond(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        offered.append({tool.name for tool in info.function_tools})
        if len(offered) == 1:
            return ModelResponse(parts=[ToolCallPart("search_tools", {"queries": ["plugins"]})])
        if len(offered) == 2:
            return ModelResponse(parts=[ToolCallPart("plugins_weather_forecast", {"city": "Oslo"})])
        return ModelResponse(parts=[TextPart("done")])

    agent = build_agent(FunctionModel(respond), categories=categories, dormant=dormant)
    _ = await agent.run("forecast?", deps=_ctx(store, secrets, runtime).deps)

    assert "plugins_weather_forecast" not in offered[0]
    assert "plugins_weather_forecast" in offered[1]
    assert runtime.calls[0].args == {"city": "Oslo"}
