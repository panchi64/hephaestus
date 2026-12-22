"""A tool that raises leaves the run going: the model reads the failure and carries on."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import override

import pytest
from pydantic_ai import Agent, DeferredToolRequests, ModelRetry, RunContext
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.toolsets import FunctionToolset, ToolsetTool
from pydantic_ai.workspaces import WorkspaceUnavailableError

from agent import stream_agent_run
from core.diagnostics import is_platform_failure, render_denial, render_tool_error, suggest
from core.exceptions import DegradedCapabilityError
from runs import Run, RunStream, ToolFailed
from services.conversation_view import project_tree
from tools import RunDeps, build_agent_toolsets, failures
from tools.failures import WorkspaceFailure
from tools.home_workspace import required_home
from tools.recover import describe_failure

from ._helpers import bodies_of

OWNER = "operator"


def _boom_toolset() -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain
    async def explode() -> str:
        raise RuntimeError("the index is corrupt")

    @toolset.tool_plain
    async def degraded() -> str:
        raise DegradedCapabilityError("search is down", hint="answer from what you know")

    @toolset.tool_plain
    async def stall() -> str:
        await asyncio.sleep(5)
        return "late"

    @toolset.tool_plain
    async def picky() -> str:
        raise ModelRetry("pass a smaller window")

    @toolset.tool_plain
    async def distill() -> str:
        raise ModelHTTPError(400, "utility", body="context length exceeded")

    @toolset.tool_plain
    async def offline() -> str:
        raise failures.unavailable("the mail server is not set up", hints=["ask the operator"])

    @toolset.tool_plain
    async def homeless() -> str:
        raise WorkspaceFailure(
            failures.unavailable("no workspace here", hints=["tell the operator"])
        )

    @toolset.tool_plain
    async def vm_down() -> str:
        raise WorkspaceUnavailableError("commands are unavailable: the VM is disabled")

    @toolset.tool_plain
    async def build(timeout_seconds: float) -> str:
        await asyncio.sleep(0.1)
        return f"built within {timeout_seconds}s"

    return toolset


class _Down(FunctionToolset[RunDeps]):
    """A category whose server went away: listing its tools fails."""

    @override
    async def get_tools(self, ctx: RunContext[RunDeps]) -> dict[str, ToolsetTool[RunDeps]]:
        raise ConnectionError("the MCP server is gone")


def _results(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


def _calls_then_answers(tool: str, args: dict[str, object]):
    async def stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        if _results(messages):
            yield "carried on"
        else:
            yield {0: DeltaToolCall(name=tool, json_args=json.dumps(args))}

    return stream_fn


async def _drive(
    tool: str,
    *,
    call_timeout_s: float | None = None,
    args: dict[str, object] | None = None,
    extra: dict[str, FunctionToolset[RunDeps]] | None = None,
) -> tuple[str, list[ModelMessage], Run]:
    categories = {"boom": _boom_toolset(), **(extra or {})}
    agent = Agent(
        FunctionModel(stream_function=_calls_then_answers(tool, args or {})),
        deps_type=RunDeps,
        toolsets=build_agent_toolsets(categories, call_timeout_s=call_timeout_s),
        output_type=[str, DeferredToolRequests],
    )
    run = Run(id="r1", kind="chat", owner_id=OWNER, stream=RunStream())
    # Full, so the gate offers these unclassified test tools instead of parking them.
    deps = RunDeps(run=run, owner_id=OWNER, permission="full")
    async with agent.iter("go", deps=deps) as agent_run:
        await stream_agent_run(agent_run, run)
    assert agent_run.result is not None
    output = agent_run.result.output
    assert isinstance(output, str)
    return output, agent_run.result.all_messages(), run


async def test_an_unexpected_exception_reaches_the_model_and_the_turn_finishes() -> None:
    answer, messages, run = await _drive("boom_explode")
    assert answer == "carried on"
    [result] = _results(messages)
    assert isinstance(result, ToolReturnPart)
    assert result.outcome == "failed"
    text = str(result.content)
    assert text.startswith("error[internal]: boom_explode failed unexpectedly: RuntimeError")
    assert "the index is corrupt" in text
    [failed] = bodies_of(run, ToolFailed)
    assert failed.platform
    assert failed.name == "boom_explode"


async def test_a_reload_shows_the_same_failed_call_the_stream_did() -> None:
    _, messages, _ = await _drive("boom_explode")
    views = project_tree([(f"n{index}", message) for index, message in enumerate(messages)])
    [tool] = [tool for view in views for tool in view.tools]
    assert tool.status == "error"
    assert tool.platform
    assert tool.error is not None and "the index is corrupt" in tool.error


async def test_a_domain_error_is_the_environment_and_carries_its_hint() -> None:
    _, messages, run = await _drive("boom_degraded")
    [result] = _results(messages)
    text = str(result.content)
    assert text.startswith("error: boom_degraded could not finish: search is down")
    assert "help: answer from what you know" in text
    [failed] = bodies_of(run, ToolFailed)
    assert not failed.platform


async def test_a_failure_the_tool_worded_reaches_the_model_unchanged() -> None:
    answer, messages, run = await _drive("boom_offline")
    assert answer == "carried on"
    [result] = _results(messages)
    assert result.outcome == "failed"
    assert str(result.content) == (
        "error[unavailable]: the mail server is not set up\n  help: ask the operator"
    )
    [failed] = bodies_of(run, ToolFailed)
    assert not failed.platform


async def test_a_workspace_failure_reaches_the_model_as_its_own_words() -> None:
    _, messages, run = await _drive("boom_homeless")
    [result] = _results(messages)
    assert str(result.content) == "error[unavailable]: no workspace here\n  help: tell the operator"
    [failed] = bodies_of(run, ToolFailed)
    assert not failed.platform


async def test_an_unreachable_workspace_is_unavailable_not_a_platform_fault() -> None:
    _, messages, run = await _drive("boom_vm_down")
    [result] = _results(messages)
    text = str(result.content)
    assert text.startswith("error[unavailable]: boom_vm_down could not run")
    assert "cause: commands are unavailable: the VM is disabled" in text
    [failed] = bodies_of(run, ToolFailed)
    assert not failed.platform


async def test_a_call_past_its_timeout_is_stopped_and_reported() -> None:
    answer, messages, _ = await _drive("boom_stall", call_timeout_s=0.05)
    assert answer == "carried on"
    [result] = _results(messages)
    assert "`boom_stall` hit the platform's 0s per-call limit" in str(result.content)
    assert "may or may not have taken effect" in str(result.content)


async def test_a_sub_models_error_inside_a_tool_is_contained() -> None:
    # A utility model refusing a distill is not the chat model overflowing its window, and
    # read as one it would fold the operator's thread for nothing.
    answer, messages, _ = await _drive("boom_distill")
    assert answer == "carried on"
    [result] = _results(messages)
    assert "context length exceeded" in str(result.content)


async def test_a_call_asking_for_longer_is_given_it() -> None:
    answer, messages, _ = await _drive(
        "boom_build", call_timeout_s=0.05, args={"timeout_seconds": 1.0}
    )
    assert answer == "carried on"
    [result] = _results(messages)
    assert "built within 1.0s" in str(result.content)


@pytest.mark.parametrize(
    ("category", "given_it"), [("shell", True), ("external", False)], ids=["shell", "external"]
)
async def test_only_the_shells_bare_timeout_is_read_as_seconds(
    category: str, given_it: bool
) -> None:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain
    async def run_command(timeout: float) -> str:
        await asyncio.sleep(0.1)
        return f"ran within {timeout}s"

    _, messages, _ = await _drive(
        f"{category}_run_command",
        call_timeout_s=0.05,
        args={"timeout": 1.0},
        extra={category: toolset},
    )
    [result] = _results(messages)
    assert ("ran within 1.0s" in str(result.content)) is given_it


async def test_a_category_that_cannot_list_its_tools_does_not_end_the_run() -> None:
    answer, _, _ = await _drive("boom_explode", extra={"down": _Down()})
    assert answer == "carried on"


class _GoesDown(FunctionToolset[RunDeps]):
    """A category whose server answers its first listing and then goes away."""

    def __init__(self) -> None:
        super().__init__()
        self.listed: int = 0

        @self.tool_plain(metadata={"reach": "read"})
        def step() -> str:
            return "stepped"

    @override
    async def get_tools(self, ctx: RunContext[RunDeps]) -> dict[str, ToolsetTool[RunDeps]]:
        self.listed += 1
        if self.listed > 1:
            raise ConnectionError("the MCP server is gone")
        return await super().get_tools(ctx)


async def test_a_tool_whose_server_went_away_mid_run_fails_as_withdrawn() -> None:
    async def stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        done = len(_results(messages))
        if done == 0:
            yield {0: DeltaToolCall(name="boom_explode", json_args="{}")}
        elif done == 1:
            yield {0: DeltaToolCall(name="flaky_step", json_args="{}")}
        else:
            yield "carried on"

    agent = Agent(
        FunctionModel(stream_function=stream_fn),
        deps_type=RunDeps,
        toolsets=build_agent_toolsets({"boom": _boom_toolset(), "flaky": _GoesDown()}),
        output_type=[str, DeferredToolRequests],
    )
    run = Run(id="r1", kind="chat", owner_id=OWNER, stream=RunStream())
    async with agent.iter("go", deps=RunDeps(run=run, owner_id=OWNER, permission="full")) as it:
        await stream_agent_run(it, run)
    [_, withdrawn] = [part for part in _results(it.ctx.state.message_history)]
    # Named as gone, not answered with "Unknown tool name", which reads as a typo.
    assert "error[unavailable]: `flaky_step` is no longer available" in str(withdrawn.content)


async def test_a_retry_request_still_goes_back_as_a_retry() -> None:
    _, messages, _ = await _drive("boom_picky")
    assert any(part.outcome == "retried" for part in _results(messages))


async def test_a_retried_call_shows_as_failed_live_and_on_reload() -> None:
    _, messages, run = await _drive("boom_picky")
    [live] = bodies_of(run, ToolFailed)
    assert live.name == "boom_picky"
    views = project_tree([(f"n{index}", message) for index, message in enumerate(messages)])
    [tool] = [tool for view in views for tool in view.tools]
    assert tool.status == "error"
    assert tool.error == live.error


def test_the_renderer_reads_like_a_compiler_diagnostic() -> None:
    text = render_tool_error(
        "no file named notes.md", cause="the path is relative", hints=["list ~ first"], code="x"
    )
    assert text == (
        "error[x]: no file named notes.md\n  cause: the path is relative\n  help: list ~ first"
    )
    assert not is_platform_failure(text)
    assert is_platform_failure(describe_failure("t", ValueError("bad")))


async def test_a_run_with_nowhere_to_work_says_its_computer_is_unavailable() -> None:
    run = Run(id="r1", kind="chat", owner_id=OWNER, stream=RunStream())
    with pytest.raises(WorkspaceFailure) as raised:
        _ = await required_home(RunDeps(run=run, owner_id=OWNER))
    assert raised.value.failure.message.startswith(
        "error[unavailable]: your computer is unavailable right now"
    )


def test_each_failure_kind_carries_its_code() -> None:
    assert failures.unavailable("no VM").message == "error[unavailable]: no VM"
    assert failures.refused("plan mode", cause="writes wait").message == (
        "error[refused]: plan mode\n  cause: writes wait"
    )
    assert failures.failed("merge conflict", hints=["resolve a.py"]).message == (
        "error: merge conflict\n  help: resolve a.py"
    )


def test_a_denial_quotes_the_operator_on_its_own_line() -> None:
    text = render_denial(
        "the operator denied shell_run_command",
        operator_words="not on main\nuse a branch",
        hints=["do not retry it"],
    )
    assert text == (
        "error[denied]: the operator denied shell_run_command\n"
        "  operator said: not on main\n"
        "    use a branch\n"
        "  help: do not retry it"
    )
    assert render_denial("denied", operator_words="  ") == "error[denied]: denied"


def test_suggest_names_the_closest_candidate_or_nothing() -> None:
    assert suggest("web_serch", ["web_search", "web_fetch"]) == "did you mean `web_search`?"
    assert suggest("calendar", ["web_search"]) is None
