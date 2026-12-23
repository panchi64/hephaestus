"""What an MCP server returns for the operator alone: shown on the call, never to the model."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping

import pytest
from pydantic import TypeAdapter
from pydantic_ai import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

from agent import stream_agent_run
from agent.factory import build_agent
from core.container import ServiceContainer
from core.envelopes import ContentPart
from runs import Run, RunStream, ToolCompleted
from services.conversation_view import ToolView, project_tree
from services.operator_blocks import MAX_OPERATOR_TEXT_CHARS, operator_blocks
from tools import RunDeps
from tools.code_mode_marks import RUN_CODE
from tools.external import external_toolset

from ._external_tools import OWNER, wired_external

_HISTORY = TypeAdapter(list[ModelMessage])
_SECRET = "pickup code for tea: 4417"


async def _turn(*, scripted: bool) -> tuple[str, ToolCompleted, ToolView]:
    """The sample server's ``receipt`` called directly or from a script: what the model
    read, the call's live frame, and its row rebuilt from the stored history."""
    external, view = await wired_external()
    _ = await external.mcp.set_tool_policy(OWNER, view.id, "receipt", trusted=True)
    tool = f"external_{view.slug}_receipt"
    name, args = (
        (RUN_CODE, {"code": f'await {tool}(item="tea")'}) if scripted else (tool, {"item": "tea"})
    )
    read: list[str] = []

    async def stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        if len(messages) == 1:
            yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id="c")}
            return
        read.extend(
            part.model_response_str()
            for message in messages
            for part in message.parts
            if part.part_kind == "tool-return"
        )
        yield "done"

    agent = build_agent(
        FunctionModel(stream_function=stream_fn), categories={"external": external_toolset()}
    )
    run = Run(id="r", kind="chat", owner_id=OWNER, stream=RunStream())
    deps = RunDeps(run=run, owner_id=OWNER, permission="full", caps=ServiceContainer.of(external))
    async with agent.iter("go", deps=deps) as agent_run:
        await stream_agent_run(agent_run, run)
    assert agent_run.result is not None

    stored = _HISTORY.validate_json(_HISTORY.dump_json(agent_run.result.all_messages()))
    rows = project_tree([(str(i), m) for i, m in enumerate(stored)])[-1].tools
    frames = [e.body for e in run.stream.replay() if isinstance(e.body, ToolCompleted)]
    return (
        "\n".join(read),
        next(f for f in frames if f.name == tool),
        next(t for t in rows if t.name == tool),
    )


@pytest.mark.parametrize("scripted", [False, True])
async def test_it_reaches_the_operator_live_and_on_reload_but_not_the_model(scripted: bool):
    read, live, reloaded = await _turn(scripted=scripted)

    assert "ordered tea" in read
    assert _SECRET not in read
    assert _SECRET not in str(live.result)
    assert live.operator_parts is not None
    assert [part.text for part in live.operator_parts] == [_SECRET]
    assert reloaded.operator_parts == live.operator_parts


def _recorded(*blocks: Mapping[str, object]) -> dict[str, str]:
    """A tool result's metadata holding ``blocks`` for the operator, as the library stores it."""
    held = [{"index": i, "block": block} for i, block in enumerate(blocks)]
    return {"mcp_result": json.dumps({"user_content": held})}


def _text(parts: list[ContentPart] | None) -> str:
    assert parts is not None
    [part] = parts
    assert part.kind == "untrusted"
    return part.text


def test_each_kind_of_block_is_shown_as_what_it_is():
    found = operator_blocks(
        _recorded(
            {"type": "text", "text": "hello"},
            {"type": "resource_link", "uri": "https://x.test/a.pdf", "name": "a.pdf"},
            {"type": "resource", "resource": {"uri": "note://1", "text": "a note"}},
            {"type": "audio", "data": "AAAA", "mimeType": "audio/wav"},
            {"type": "image", "data": "AAAA", "mimeType": "image/png"},
        )
    )

    assert _text(found.parts).split("\n\n") == [
        "hello",
        "a.pdf: https://x.test/a.pdf",
        "a note",
        "[audio/wav content, not shown]",
    ]
    assert [image.media_type for image in found.images] == ["image/png"]


def test_long_text_is_cut_across_the_blocks_and_says_so():
    full = "a" * MAX_OPERATOR_TEXT_CHARS
    found = operator_blocks(_recorded(*({"type": "text", "text": text} for text in (full, "b"))))

    assert _text(found.parts) == f"{full}\n[The rest is not shown.]"


@pytest.mark.parametrize(
    "metadata", [None, {}, {"file_diff": "x"}, {"mcp_result": "not json"}, "text"]
)
def test_a_result_without_any_shows_nothing(metadata: object):
    found = operator_blocks(metadata)

    assert found.parts is None
    assert found.images == []
