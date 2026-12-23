"""`run_code`: the tools a thread's level clears unasked, callable from one script.

Covers what a script may call (read off the composed stack at the live level) and what
happens to a call it makes (ruled on inline, or refused with a pointer to call it directly).
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Mapping

from pydantic import JsonValue, TypeAdapter
from pydantic_ai import (
    AgentRunResult,
    ApprovalRequired,
    CallDeferred,
    DeferredToolRequests,
    FunctionToolset,
    RunContext,
)
from pydantic_ai import ToolFailed as PydanticToolFailed
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets.abstract import AbstractToolset, ToolsetTool
from pydantic_ai.usage import RunUsage

from agent import stream_agent_run
from agent.code_mode import (
    NATIVE_ONLY,
    UNCAUGHT_NOTE,
    CodeModeLimits,
    call_directly_message,
    code_mode_capability,
    code_mode_limits,
)
from agent.factory import build_agent
from core.config import Settings
from core.container import ServiceContainer
from runs import Run, RunStream, ToolCompleted, ToolFailed, ToolStarted
from services.conversation_view import ToolView, project_tree
from services.permissions import PermissionLevel, blocked_message
from services.search import SearchResults, SearchService
from tools import RunDeps, build_agent_toolsets, core_categories
from tools.code_mode_marks import RUN_CODE
from tools.search import ALREADY_SEARCHED, web_toolset

from ._json import s
from .command_workspace import command_workspace

_METADATA = TypeAdapter(dict[str, JsonValue])
_JSON = TypeAdapter(JsonValue)


def _result_of(body: ToolCompleted | ToolView) -> JsonValue:
    return _JSON.validate_python(vars(body)["result"])


def _run() -> Run:
    return Run(id="t", kind="chat", owner_id="operator", stream=RunStream())


def _probe_category() -> FunctionToolset[RunDeps]:
    """One tool per reach the levels split on."""
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool_plain(metadata={"reach": "read"})
    def look(name: str) -> str:
        return f"saw {name}"

    @toolset.tool_plain(metadata={"reach": "inside"})
    def jot(text: str) -> str:
        return f"wrote {text}"

    @toolset.tool_plain(metadata={"reach": "exit"})
    def launch(what: str) -> str:
        return f"ran {what}"

    return toolset


def _wrapped(categories: Mapping[str, AbstractToolset[RunDeps]]) -> AbstractToolset[RunDeps]:
    stack = build_agent_toolsets(categories)[0]
    wrapper = code_mode_capability().get_wrapper_toolset(stack)
    assert wrapper is not None
    return wrapper


_SIGNATURE = re.compile(r"^(?:async )?def (\w+)\(", re.MULTILINE)


def _callable(tools: dict[str, ToolsetTool[RunDeps]]) -> set[str]:
    """What a script may call: the functions ``run_code``'s description declares."""
    return set(_SIGNATURE.findall(tools[RUN_CODE].tool_def.description or ""))


async def _script_catalog(permission: PermissionLevel) -> tuple[set[str], set[str]]:
    """``(what a script may call, what the model is offered directly)`` at this level."""
    categories = {**core_categories(), "x": _probe_category()}
    deps = RunDeps(run=_run(), owner_id="operator", permission=permission)
    ctx = RunContext(deps=deps, workspace=command_workspace(), model=TestModel(), usage=RunUsage())
    tools = await _wrapped(categories).get_tools(ctx)
    return set(_callable(tools)), set(tools) - {RUN_CODE}


class TestWhatAScriptMayCall:
    async def test_plan_folds_the_reads_and_the_plan_writer(self):
        folded, _ = await _script_catalog("plan")
        assert {"x_look", "files_read_file", "files_grep", "files_write_file"} <= folded
        assert not {"x_jot", "x_launch"} & folded

    async def test_auto_folds_what_stays_inside_the_computer(self):
        folded, _ = await _script_catalog("auto")
        assert {"x_look", "x_jot", "files_write_file"} <= folded
        assert "x_launch" not in folded

    async def test_full_folds_what_it_clears(self):
        folded, _ = await _script_catalog("full")
        assert {"x_look", "x_jot", "x_launch"} <= folded

    async def test_the_turn_shaping_tools_never_fold(self):
        for level in ("plan", "auto", "full"):
            folded, direct = await _script_catalog(level)
            assert not NATIVE_ONLY & folded, level
            assert "plan_enter" in direct, level

    async def test_the_code_runners_stay_direct(self):
        folded, direct = await _script_catalog("full")
        assert "shell_run_command" in direct and "shell_run_command" not in folded
        assert "shell_start_command" not in folded

    async def test_a_folded_tool_is_still_a_direct_call(self):
        folded, direct = await _script_catalog("auto")
        assert folded <= direct

    async def test_a_level_change_moves_the_catalog_at_the_next_read(self):
        """`CodeMode` re-reads the catalog every step, off the live `deps.permission`."""
        categories = {**core_categories(), "x": _probe_category()}
        stack = _wrapped(categories)
        deps = RunDeps(run=_run(), owner_id="operator", permission="auto")
        ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
        assert "x_jot" in _callable(await stack.get_tools(ctx))
        deps.permission = "plan"
        assert "x_jot" not in _callable(await stack.get_tools(ctx))

    async def test_a_filed_report_leaves_the_offer_unchanged(self):
        stack = _wrapped({**core_categories(), "x": _probe_category()})
        deps = RunDeps(run=_run(), owner_id="operator", permission="auto")
        ctx = RunContext(
            deps=deps, workspace=command_workspace(), model=TestModel(), usage=RunUsage()
        )
        before = set(await stack.get_tools(ctx))
        deps.reported = True
        assert set(await stack.get_tools(ctx)) == before

    async def test_run_code_is_described_as_a_read_with_a_narration(self):
        categories = {**core_categories(), "x": _probe_category()}
        stack = _wrapped(categories)
        deps = RunDeps(run=_run(), owner_id="operator", permission="auto")
        tool_def = (
            await stack.get_tools(RunContext(deps=deps, model=TestModel(), usage=RunUsage()))
        )[RUN_CODE].tool_def
        assert tool_def.metadata is not None
        assert tool_def.metadata["reach"] == "read"
        assert "narration" in tool_def.parameters_json_schema["properties"]
        description = tool_def.description
        assert description is not None
        assert "async def x_look(" in description
        assert "narration" not in description.split("```python", 1)[1]


class TestTheLimits:
    def test_the_call_cap_is_the_scripts_own(self):
        assert code_mode_limits(Settings()).max_tool_calls == 25
        assert code_mode_limits(Settings(code_mode_max_tool_calls=10)).max_tool_calls == 10


def _script_then_answer(code: str, *, direct: tuple[str, dict[str, str]] | None = None):
    """A model that sends one call — a script, or ``direct`` — then answers."""
    seen: list[list[ModelMessage]] = []

    async def stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        seen.append(messages)
        if len(seen) == 1:
            if direct is not None:
                yield {0: DeltaToolCall(name=direct[0], json_args=json.dumps(direct[1]))}
            else:
                yield {
                    0: DeltaToolCall(
                        name=RUN_CODE, json_args=json.dumps({"code": code}), tool_call_id="s"
                    )
                }
        else:
            yield "done"

    return FunctionModel(stream_function=stream_fn), seen


def _gated_categories(calls: list[str]) -> dict[str, AbstractToolset[RunDeps]]:
    """A catalog read (`platform_search`) and an unclassified tool; both raise
    ApprovalRequired until approved."""
    platform: FunctionToolset[RunDeps] = FunctionToolset()

    @platform.tool
    async def search(ctx: RunContext[RunDeps], query: str) -> str:
        if not ctx.tool_call_approved:
            raise ApprovalRequired()
        calls.append("retrieve")
        return f"passages for {query}"

    other: FunctionToolset[RunDeps] = FunctionToolset()

    # Declared a read so the level folds it, but absent from the shipped catalog, so Auto
    # won't clear it unreviewed.
    @other.tool(metadata={"reach": "read"})
    async def recall(ctx: RunContext[RunDeps], query: str) -> str:
        _ = query
        if not ctx.tool_call_approved:
            raise ApprovalRequired()
        calls.append("recall")
        return "secret"

    @other.tool_plain(metadata={"reach": "read"})
    def look(name: str) -> str:
        calls.append(f"look:{name}")
        return f"saw {name}"

    @other.tool_plain(metadata={"reach": "inside"})
    def jot(text: str) -> str:
        calls.append(f"jot:{text}")
        return f"wrote {text}"

    @other.tool_plain(metadata={"reach": "exit"})
    def launch(text: str) -> str:
        calls.append(f"launch:{text}")
        return f"sent {text}"

    return {"platform": platform, "x": other}


async def _drive(
    model: Model,
    categories: Mapping[str, AbstractToolset[RunDeps]],
    *,
    permission: PermissionLevel = "auto",
    limits: CodeModeLimits | None = None,
    caps: ServiceContainer | None = None,
) -> tuple[Run, AgentRunResult[DeferredToolRequests | str], RunDeps]:
    agent = build_agent(model, categories=categories, code_mode=limits)
    run = _run()
    deps = RunDeps(
        run=run, owner_id="operator", permission=permission, caps=caps or ServiceContainer()
    )
    async with agent.iter("go", deps=deps) as agent_run:
        await stream_agent_run(agent_run, run)
    assert agent_run.result is not None
    return run, agent_run.result, deps


def _frames(run: Run) -> list[ToolStarted | ToolCompleted | ToolFailed]:
    bodies = [e.body for e in run.stream.replay() if e.body.type.startswith("tool.")]
    return [b for b in bodies if isinstance(b, ToolStarted | ToolCompleted | ToolFailed)]


def _script_result(run: Run, call_id: str = "s") -> ToolCompleted:
    return next(
        f for f in _frames(run) if isinstance(f, ToolCompleted) and f.tool_call_id == call_id
    )


class TestAScriptsCalls:
    async def test_a_self_gated_read_clears_inline_at_auto(self):
        calls: list[str] = []
        model, _ = _script_then_answer('r = await platform_search(query="q")\nr')
        run, result, _ = await _drive(model, _gated_categories(calls))

        assert calls == ["retrieve"]
        assert result.output == "done"
        nested = [f for f in _frames(run) if f.parent_tool_call_id == "s"]
        assert [f.type for f in nested] == ["tool.started", "tool.completed"]
        completed = nested[1]
        assert isinstance(completed, ToolCompleted)
        assert _result_of(completed) == "passages for q"
        script = _script_result(run)
        assert _result_of(script) == "passages for q"
        order = [(f.type, f.tool_call_id) for f in _frames(run)]
        assert order == [
            ("tool.started", "s"),
            ("tool.started", "s__1"),
            ("tool.completed", "s__1"),
            ("tool.completed", "s"),
        ]

    async def test_one_that_needs_the_operator_is_refused_with_the_way_round(self):
        calls: list[str] = []
        code = (
            'out = ""\n'
            "try:\n"
            '    await x_recall(query="q")\n'
            "except Exception as e:\n"
            "    out = str(e)\n"
            "out"
        )
        model, _ = _script_then_answer(code)
        run, result, _ = await _drive(model, _gated_categories(calls))

        assert calls == []
        assert not isinstance(result.output, DeferredToolRequests)
        failed = next(f for f in _frames(run) if isinstance(f, ToolFailed))
        assert failed.parent_tool_call_id == "s"
        assert "directly, outside `run_code`" in failed.error
        script = _script_result(run)
        assert "directly, outside `run_code`" in s(_result_of(script))

    async def test_a_tool_held_in_a_variable_runs_as_a_nested_call(self):
        calls: list[str] = []
        model, _ = _script_then_answer('f = x_look\nawait f(name="a")')
        run, _, _ = await _drive(model, _gated_categories(calls))

        assert calls == ["look:a"]
        nested = [f for f in _frames(run) if f.parent_tool_call_id == "s"]
        assert [(f.type, f.name) for f in nested] == [
            ("tool.started", "x_look"),
            ("tool.completed", "x_look"),
        ]

    async def test_a_tool_held_in_a_variable_still_needs_the_operator(self):
        calls: list[str] = []
        code = (
            "f = x_recall\n"
            'out = ""\n'
            "try:\n"
            '    await f(query="q")\n'
            "except Exception as e:\n"
            "    out = str(e)\n"
            "out"
        )
        model, _ = _script_then_answer(code)
        run, _, _ = await _drive(model, _gated_categories(calls))

        assert calls == []
        failed = next(f for f in _frames(run) if isinstance(f, ToolFailed))
        assert (failed.name, failed.parent_tool_call_id) == ("x_recall", "s")
        assert "directly, outside `run_code`" in failed.error

    async def test_a_tool_the_level_does_not_fold_has_no_name_to_hold(self):
        calls: list[str] = []
        model, _ = _script_then_answer('f = x_launch\nawait f(text="a")')
        run, _, _ = await _drive(model, _gated_categories(calls))

        assert calls == []
        failed = next(f for f in _frames(run) if isinstance(f, ToolFailed))
        assert failed.tool_call_id == "s"
        assert "x_launch" in failed.error

    async def test_the_same_call_made_directly_still_parks(self):
        calls: list[str] = []
        model, _ = _script_then_answer("", direct=("x_recall", {"query": "q"}))
        _, result, _ = await _drive(model, _gated_categories(calls))

        assert isinstance(result.output, DeferredToolRequests)
        assert [c.tool_name for c in result.output.approvals] == ["x_recall"]
        assert calls == []

    @staticmethod
    async def _narrowed_to(
        level: PermissionLevel, *, start: PermissionLevel = "auto", tool: str = "x_jot"
    ) -> tuple[list[str], Run]:
        """A script that narrows the thread from ``start`` to ``level``, then calls a tool
        its earlier catalog offers."""
        calls: list[str] = []
        categories = _gated_categories(calls)
        narrow: FunctionToolset[RunDeps] = FunctionToolset()

        @narrow.tool(metadata={"reach": "read"})
        async def down(ctx: RunContext[RunDeps]) -> str:
            ctx.deps.permission = level
            return "narrowed"

        categories["n"] = narrow
        code = (
            "await n_down()\n"
            'out = ""\n'
            "try:\n"
            f'    await {tool}(text="a")\n'
            "except Exception as e:\n"
            "    out = str(e)\n"
            "out"
        )
        model, _ = _script_then_answer(code)
        run, _, _ = await _drive(model, categories, permission=start)
        return calls, run

    async def test_a_level_that_moved_under_the_script_refuses_what_it_no_longer_clears(self):
        calls, run = await self._narrowed_to("auto", start="full", tool="x_launch")

        assert calls == []
        failed = next(f for f in _frames(run) if isinstance(f, ToolFailed))
        assert failed.name == "x_launch"
        assert failed.error == call_directly_message("x_launch")
        assert failed.denied

    async def test_a_level_that_now_withholds_the_tool_says_so_rather_than_the_way_round(self):
        """At Plan a direct call is refused too, so "call it directly" would mislead the model."""
        calls, run = await self._narrowed_to("plan")

        assert calls == []
        failed = next(f for f in _frames(run) if isinstance(f, ToolFailed))
        assert failed.name == "x_jot"
        assert failed.error == blocked_message("plan", "x_jot")
        assert failed.denied

    async def test_a_call_deferred_for_someone_else_to_run_fails_with_the_way_round(self):
        """A deferred call can't be awaited in a script: it fails in place and its row settles."""
        calls: list[str] = []
        categories = _gated_categories(calls)
        elsewhere: FunctionToolset[RunDeps] = FunctionToolset()

        @elsewhere.tool_plain(metadata={"reach": "read"})
        def handoff() -> str:
            raise CallDeferred()

        categories["e"] = elsewhere
        code = (
            'out = ""\ntry:\n    await e_handoff()\nexcept Exception as e:\n    out = str(e)\nout'
        )
        model, _ = _script_then_answer(code)
        run, result, _ = await _drive(model, categories)

        assert not isinstance(result.output, DeferredToolRequests)
        nested = [f for f in _frames(run) if f.parent_tool_call_id == "s"]
        assert [f.type for f in nested] == ["tool.started", "tool.failed"]
        nested_failure = nested[1]
        assert isinstance(nested_failure, ToolFailed)
        assert nested_failure.error.startswith("error[refused]:")
        assert "directly, outside `run_code`" in nested_failure.error
        assert not nested_failure.denied
        assert "directly, outside `run_code`" in s(_result_of(_script_result(run)))

    async def test_the_call_cap_is_enforced(self):
        calls: list[str] = []
        code = 'for n in ["a", "b", "c"]:\n    await x_look(name=n)\n"ok"'
        model, seen = _script_then_answer(code)
        _ = await _drive(model, _gated_categories(calls), limits=CodeModeLimits(max_tool_calls=2))

        assert calls == ["look:a", "look:b"]
        retry = next(
            part
            for message in seen[1]
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.outcome == "retried"
        )
        assert "2 nested tool calls" in retry.model_response_str()

    async def test_a_reload_rebuilds_the_scripts_rows(self):
        """The cold view rebuilds the script's calls from its own result, after store
        serialization turns parts into dicts."""
        from pydantic import TypeAdapter
        from pydantic_ai.messages import ModelMessage

        calls: list[str] = []
        code = (
            'a, b = await asyncio.gather(x_look(name="a"), x_look(name="b"))\n'
            "try:\n"
            '    await x_recall(query="q")\n'
            "except Exception:\n"
            "    pass\n"
            "[a, b]"
        )
        model, _ = _script_then_answer("import asyncio\n" + code)
        _, result, _ = await _drive(model, _gated_categories(calls))

        adapter = TypeAdapter(list[ModelMessage])
        stored = adapter.validate_json(adapter.dump_json(result.all_messages()))
        returned = next(
            part
            for message in stored
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.tool_name == RUN_CODE
        )
        assert _METADATA.validate_python(vars(returned)["metadata"])["code_mode"] is True

        for messages in (result.all_messages(), stored):
            views = project_tree([(str(i), m) for i, m in enumerate(messages)])
            tools = views[-1].tools
            assert [t.name for t in tools] == [RUN_CODE, "x_look", "x_look", "x_recall"]
            script, *nested = tools
            assert script.parent_tool_call_id is None
            assert {t.parent_tool_call_id for t in nested} == {"s"}
            assert [t.status for t in nested] == ["ok", "ok", "error"]
            assert nested[0].args == {"name": "a"} and _result_of(nested[0]) == "saw a"
            assert nested[2].error is not None
            assert "directly, outside `run_code`" in nested[2].error

        from routes.conversations import message_out

        out = message_out(project_tree([(str(i), m) for i, m in enumerate(stored)])[-1], {})
        assert [t.parent_tool_call_id for t in out.tools] == [None, "s", "s", "s"]
        assert out.model_dump()["tools"][1]["parent_tool_call_id"] == "s"


_BROKEN = "error[unavailable]: the probe is unavailable\n  help: try later"


def _failing_categories(calls: list[str]) -> dict[str, AbstractToolset[RunDeps]]:
    """A read that works and one that always fails terminally."""
    probe: FunctionToolset[RunDeps] = FunctionToolset()

    @probe.tool_plain(metadata={"reach": "read"})
    def look(name: str) -> str:
        calls.append(f"look:{name}")
        return f"saw {name}"

    @probe.tool_plain(metadata={"reach": "read"})
    def broken() -> str:
        calls.append("broken")
        raise PydanticToolFailed(_BROKEN)

    return {"x": probe}


def _scripts_then_answer(codes: list[str]):
    """A model that sends each script in turn, ids ``s0``, ``s1``…, then answers."""
    seen: list[list[ModelMessage]] = []

    async def stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        seen.append(messages)
        step = len(seen) - 1
        if step < len(codes):
            arguments = json.dumps({"code": codes[step]})
            yield {0: DeltaToolCall(name=RUN_CODE, json_args=arguments, tool_call_id=f"s{step}")}
        else:
            yield "done"

    return FunctionModel(stream_function=stream_fn), seen


def _script_parts(seen: list[list[ModelMessage]]) -> list[ToolReturnPart]:
    return [
        part
        for message in seen[-1]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == RUN_CODE
    ]


class _FakeSearch:
    def __init__(self) -> None:
        self.queries: list[str] = []

    async def search(
        self,
        _owner_id: str,
        query: str,
        *,
        limit: int = 10,
        time_range: str | None = None,
        category: str = "web",
    ) -> SearchResults:
        _ = (limit, time_range, category)
        self.queries.append(query)
        return SearchResults(instruction="", results=[])


class TestAFailingCallInAScript:
    async def test_an_uncaught_failure_fails_the_script_without_spending_retries(self):
        """Four scripts in a row that die of the same failure leave the turn running: each
        fails `run_code` rather than retrying it, and the model reads the call's text."""
        calls: list[str] = []
        code = 'print("before")\nawait x_look(name="a")\nawait x_broken()\n"unreached"'
        model, seen = _scripts_then_answer([code] * 4)
        run, result, _ = await _drive(model, _failing_categories(calls))

        assert result.output == "done"
        parts = _script_parts(seen)
        assert [part.outcome for part in parts] == ["failed"] * 4
        text = s(_JSON.validate_python(parts[0].content))
        assert _BROKEN in text
        assert UNCAUGHT_NOTE in text
        assert "calls that finished before it: x_look" in text
        assert "before" in text
        script_frames = [f for f in _frames(run) if f.tool_call_id == "s0"]
        assert [f.type for f in script_frames] == ["tool.started", "tool.failed"]

    async def test_an_uncaught_denial_fails_the_script_without_spending_retries(self):
        """A call the level denies mid-script, left uncaught, fails `run_code` naming the
        call rather than spending a retry on it."""
        calls: list[str] = []
        categories = _gated_categories(calls)
        narrow: FunctionToolset[RunDeps] = FunctionToolset()

        @narrow.tool(metadata={"reach": "read"})
        async def down(ctx: RunContext[RunDeps]) -> str:
            ctx.deps.permission = "plan"
            return "narrowed"

        categories["n"] = narrow
        code = 'await n_down()\nawait x_jot(text="a")\n"unreached"'
        model, seen = _scripts_then_answer([code])
        run, result, _ = await _drive(model, categories)

        assert calls == []
        assert result.output == "done"
        parts = _script_parts(seen)
        assert [part.outcome for part in parts] == ["failed"]
        text = s(_JSON.validate_python(parts[0].content))
        assert text.startswith(blocked_message("plan", "x_jot"))
        assert UNCAUGHT_NOTE in text
        assert "the call that was denied: x_jot" in text
        assert "calls that finished before it: n_down" in text
        nested = next(
            f for f in _frames(run) if isinstance(f, ToolFailed) and f.parent_tool_call_id == "s0"
        )
        assert nested.denied

    async def test_a_bug_in_the_script_is_still_a_retry(self):
        model, seen = _scripts_then_answer(["undefined_name"])
        _ = await _drive(model, _failing_categories([]))

        assert [part.outcome for part in _script_parts(seen)] == ["retried"]

    async def test_a_caught_failure_keeps_the_scripts_other_results(self):
        """The script catches the failure and returns its other results; a reload shows the
        failed row with the text the live row had."""
        calls: list[str] = []
        code = (
            'got = [await x_look(name="a")]\n'
            "try:\n"
            "    await x_broken()\n"
            "except Exception as e:\n"
            "    got.append(str(e))\n"
            "got"
        )
        model, _ = _script_then_answer(code)
        run, result, _ = await _drive(model, _failing_categories(calls))

        assert calls == ["look:a", "broken"]
        assert _result_of(_script_result(run)) == ["saw a", _BROKEN]
        live = next(f for f in _frames(run) if isinstance(f, ToolFailed))
        assert live.error == _BROKEN

        adapter = TypeAdapter(list[ModelMessage])
        stored = adapter.validate_json(adapter.dump_json(result.all_messages()))
        tools = project_tree([(str(i), m) for i, m in enumerate(stored)])[-1].tools
        assert [(t.name, t.status) for t in tools] == [
            (RUN_CODE, "ok"),
            ("x_look", "ok"),
            ("x_broken", "error"),
        ]
        assert tools[2].error == _BROKEN

    async def test_a_repeated_search_is_a_result_the_script_can_use(self):
        """A script searching ["a", "b", "a"] completes: the repeat is a note, not a failure."""
        search = _FakeSearch()
        caps = ServiceContainer()
        caps.add(search, as_type=SearchService)
        code = 'out = []\nfor q in ["a", "b", "a"]:\n    out.append(await web_search(query=q))\nout'
        model, _ = _script_then_answer(code)
        run, _, _ = await _drive(model, {"web": web_toolset()}, caps=caps)

        assert search.queries == ["a", "b"]
        returned = _result_of(_script_result(run))
        assert isinstance(returned, list)
        assert returned[2] == ALREADY_SEARCHED

    async def test_a_failed_script_leaves_its_searches_askable(self):
        """The model never saw what a failed script searched, so the next one may search
        it again rather than being told its results are in context."""
        search = _FakeSearch()
        caps = ServiceContainer()
        caps.add(search, as_type=SearchService)
        categories = {"web": web_toolset(), **_failing_categories([])}
        first = 'await web_search(query="a")\nawait x_broken()'
        second = 'await web_search(query="a")'
        model, seen = _scripts_then_answer([first, second])
        run, _, deps = await _drive(model, categories, caps=caps)

        assert search.queries == ["a", "a"]
        assert [part.outcome for part in _script_parts(seen)] == ["failed", "success"]
        assert deps.web_dedupe.held == {}
        assert _result_of(_script_result(run, "s1")) != ALREADY_SEARCHED
