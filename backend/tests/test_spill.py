"""A tool result past the spill threshold has its oversized string leaves saved to scratch.

Driven through the real agent so the wrapper order is the app's: the recovering layer
spills every tool but a script's nested calls, and `run_code`'s own result is spilled where
the code-mode toolset returns it.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import InitVar, dataclass
from pathlib import Path
from typing import cast, override

import pytest
from pydantic_ai import FunctionToolset, ToolReturn
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets.abstract import AbstractToolset

from agent import stream_agent_run
from agent.factory import build_agent
from core.citations import Citable, Citation
from core.config import Settings
from core.container import ServiceContainer
from core.untrusted import wrap_untrusted
from runs import Run, RunStream
from services.home.scratch import HostFiles, ScratchDirs
from tools import RunDeps
from tools.code_mode_marks import RUN_CODE
from tools.files import files_toolset
from tools.limits import READ_PAGE_CHARS
from tools.spill import spill_source

LIMIT = 1000
BIG = "".join(f"line {i:04d}\n" for i in range(400))
SOURCE = "https://example.test/page"
PERSONAL = (
    "mail",
    "calendar",
    "memory",
    "vault",
    "corpus",
    "platform",
    "agents",
    "browse",
    "external",
)


@dataclass
class _Opaque:
    text: str
    scale: InitVar[int]


@dataclass
class _Found:
    text: str

    def citations(self) -> Sequence[Citation]:
        return [Citation(url=SOURCE, title="page")]


class _BrokenFiles(HostFiles):
    """A scratch whose writes fail, or block for a second and then fail."""

    def __init__(self, root: Path, *, hang: bool) -> None:
        super().__init__(root)
        self._hang: bool = hang

    @override
    def write_file(self, relpath: str, content: bytes) -> None:
        if self._hang:
            _ = threading.Event().wait(1.0)
        raise OSError("disk full")


class _BrokenScratch(ScratchDirs):
    def __init__(self, root: Path, *, hang: bool) -> None:
        super().__init__(root)
        self._hang: bool = hang

    @override
    def acquire(self, key: str) -> HostFiles:
        return _BrokenFiles(self.path(key), hang=self._hang)


def _scratch(root: Path, *, fail: bool, hang: bool) -> ScratchDirs:
    return _BrokenScratch(root, hang=hang) if fail or hang else ScratchDirs(root)


@pytest.fixture(autouse=True)
def _threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(tool_output_spill_chars=LIMIT)
    monkeypatch.setattr("tools.spill.get_settings", lambda: settings)


def _categories() -> dict[str, AbstractToolset[RunDeps]]:
    x: FunctionToolset[RunDeps] = FunctionToolset()

    @x.tool_plain(metadata={"reach": "read"})
    def small() -> str:
        return "tiny"

    @x.tool_plain(metadata={"reach": "read"})
    def big() -> str:
        return BIG

    @x.tool_plain(metadata={"reach": "read"})
    def fenced() -> str:
        return wrap_untrusted(BIG, source=SOURCE)

    @x.tool_plain(metadata={"reach": "read"})
    def record() -> dict[str, object]:
        return {"exit_code": 0, "ok": True, "stdout": BIG, "stderr": "warn"}

    @x.tool_plain(metadata={"reach": "read"})
    def page() -> dict[str, object]:
        return {"n": 1, "body": wrap_untrusted(BIG, source=SOURCE)}

    @x.tool_plain(metadata={"reach": "read"})
    def mixed() -> str:
        return f"TRUSTED HEADER\n{wrap_untrusted(BIG, source=SOURCE)}\nTRUSTED FOOTER"

    @x.tool_plain(metadata={"reach": "read"})
    def cited() -> _Found:
        return _Found(text=BIG)

    @x.tool_plain(metadata={"reach": "read"})
    def returned() -> ToolReturn[str]:
        return ToolReturn(return_value=BIG, content="a side note", metadata={"k": 1})

    @x.tool_plain(metadata={"reach": "read"})
    def fences_small() -> str:
        return "\n".join(wrap_untrusted(f"snippet {i}", source=SOURCE) for i in range(1000))

    @x.tool_plain(metadata={"reach": "read"})
    def fences_large() -> str:
        return "\n".join(wrap_untrusted(BIG, source=SOURCE) for _ in range(200))

    @x.tool_plain(metadata={"reach": "read"})
    def many() -> list[str]:
        return [f"short entry number {i}" for i in range(500)]

    @x.tool_plain(metadata={"reach": "read"})
    def opaque() -> _Opaque:
        return _Opaque(text=BIG, scale=1)

    @x.tool_plain(metadata={"reach": "read"})
    def deep() -> list[object]:
        nested: object = "deep leaf"
        for _ in range(30):
            nested = [nested]
        return [nested, BIG, "small"]

    @x.tool_plain(metadata={"reach": "read"})
    def wide() -> dict[str, str]:
        return {"t": "漢" * 15000}

    categories: dict[str, AbstractToolset[RunDeps]] = {"x": x, "files": files_toolset()}
    for category in PERSONAL:
        personal: FunctionToolset[RunDeps] = FunctionToolset()

        @personal.tool_plain(metadata={"reach": "read"})
        def read() -> str:
            return BIG

        if category == "external":

            @personal.tool_plain(metadata={"reach": "read"})
            def page() -> str:
                return wrap_untrusted(BIG, source=SOURCE)

        categories[category] = personal
    return categories


def _model(first: str, args: dict[str, object] | None = None):
    seen: list[list[ModelMessage]] = []

    async def stream_fn(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        seen.append(messages)
        if len(seen) == 1:
            yield {
                0: DeltaToolCall(
                    name=first, json_args=json.dumps(args or {}), tool_call_id="call/1"
                )
            }
        else:
            yield "done"

    return FunctionModel(stream_function=stream_fn)


async def _run_tool(
    tmp_path: Path,
    first: str,
    args: dict[str, object] | None = None,
    *,
    caps: ServiceContainer | None = None,
    project_id: str | None = None,
    workspace_key: str = "",
    fail: bool = False,
    hang: bool = False,
    disabled: frozenset[str] | None = None,
) -> tuple[list[ModelMessage], Path]:
    caps = caps or ServiceContainer()
    caps.add(_scratch(tmp_path, fail=fail, hang=hang))
    agent = build_agent(_model(first, args), categories=_categories())
    run = Run(id="t", kind="chat", owner_id="operator", stream=RunStream())
    deps = RunDeps(
        run=run,
        owner_id="operator",
        permission="full",
        caps=caps,
        conversation_id="c1",
        project_id=project_id,
        workspace_key=workspace_key,
        disabled_tools=disabled or frozenset(),
    )
    async with agent.iter("go", deps=deps) as agent_run:
        await stream_agent_run(agent_run, run)
    assert agent_run.result is not None
    return agent_run.result.all_messages(), ScratchDirs(tmp_path).path("c1")


def _returns(messages: list[ModelMessage], tool: str) -> list[ToolReturnPart]:
    return [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == tool
    ]


def _content(messages: list[ModelMessage], tool: str) -> object:
    [part] = _returns(messages, tool)
    return cast(object, part.content)


def _saved(workspace: Path) -> list[Path]:
    return sorted((workspace / "tool-output").glob("*.txt"))


async def test_a_result_under_the_threshold_passes_unchanged(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_small")
    assert _content(messages, "x_small") == "tiny"
    assert _saved(workspace) == []


async def test_a_string_result_is_one_leaf_saved_whole_and_previewed(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_big")
    text = str(_content(messages, "x_big"))
    [saved] = _saved(workspace)
    assert re.fullmatch(r"x_big--call_1-[0-9a-f]{8}\.txt", saved.name)
    assert saved.read_text() == BIG
    assert f"/home/agent/session/tool-output/{saved.name}" in text
    assert "line 0000" in text and "line 0399" in text and "line 0200" not in text
    assert len(text) < len(BIG)


async def test_a_structured_result_keeps_its_shape_and_spills_the_big_leaf(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_record")
    content = cast(Mapping[str, object], _content(messages, "x_record"))
    assert content["exit_code"] == 0 and content["ok"] is True and content["stderr"] == "warn"
    stdout = str(content["stdout"])
    assert "tool-output/" in stdout and len(stdout) < len(BIG)
    [saved] = _saved(workspace)
    assert saved.read_text() == BIG
    assert len(saved.read_text().splitlines()) == 400


def _one_fence(text: str) -> bool:
    return (
        text.count("Content inside <untrusted") == 1
        and text.count("\n<untrusted id=") == 1
        and text.count("</untrusted id=") == 1
    )


async def test_an_untrusted_leaf_is_saved_unfenced_and_previewed_in_one_fence(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_page")
    content = cast(Mapping[str, object], _content(messages, "x_page"))
    assert content["n"] == 1
    body = str(content["body"])
    assert _one_fence(body)
    assert body.index("tool-output/") > body.index("</untrusted id=")
    [saved] = _saved(workspace)
    assert saved.name.endswith(".untrusted.txt")
    assert saved.read_text() == BIG


@pytest.mark.parametrize("args", [{}, {"offset": 100}, {"offset": 390, "limit": 5}, {"limit": 3}])
async def test_any_page_of_an_untrusted_spill_comes_back_fenced_and_bounded(
    tmp_path: Path, args: dict[str, object]
):
    page = await _read_back(tmp_path, "x_page", read_args=args)
    assert _one_fence(page) and 'source="saved output of x_page"' in page
    assert len(page) <= READ_PAGE_CHARS + 1000


async def test_a_search_that_matches_an_untrusted_spill_comes_back_fenced(tmp_path: Path):
    found = await _read_back(tmp_path, "x_page", search="line 0001")
    assert "tool-output/" in found
    assert _one_fence(found) and "saved tool output" in found


async def test_a_page_of_a_huge_spill_is_bounded(tmp_path: Path):
    page = await _read_back(tmp_path, "x_fences_large", read_args={"limit": 100_000})
    assert _one_fence(page)
    assert len(page) <= READ_PAGE_CHARS + 1000


async def test_a_plain_leaf_is_never_wrapped(tmp_path: Path):
    messages, _ = await _run_tool(tmp_path, "x_record")
    content = cast(Mapping[str, object], _content(messages, "x_record"))
    assert "untrusted" not in str(content["stdout"])


async def test_trusted_text_around_a_spilled_fence_stays_outside_it(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_mixed")
    text = str(_content(messages, "x_mixed"))
    assert _one_fence(text)
    assert text.index("TRUSTED HEADER") < text.index("Content inside <untrusted")
    assert text.index("TRUSTED FOOTER") > text.index("</untrusted id=")
    assert "TRUSTED" not in _saved(workspace)[0].read_text()


async def test_a_citable_result_is_left_whole_so_its_citations_stay_true(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_cited")
    found = _content(messages, "x_cited")
    assert isinstance(found, _Found) and isinstance(found, Citable)
    assert found.citations()[0].url == SOURCE
    assert found.text == BIG
    assert _saved(workspace) == []


@pytest.mark.parametrize("tool", ["x_fences_small", "x_fences_large"])
async def test_a_preview_of_many_fences_is_bounded(tmp_path: Path, tool: str):
    messages, workspace = await _run_tool(tmp_path, tool)
    text = str(_content(messages, tool))
    assert _one_fence(text)
    assert len(text) <= 1000 + 700
    [saved] = _saved(workspace)
    assert saved.name.endswith(".untrusted.txt") and "<untrusted" not in saved.read_text()


async def test_many_small_leaves_become_one_whole_result_preview(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_many")
    text = str(_content(messages, "x_many"))
    assert isinstance(_content(messages, "x_many"), str) and len(text) <= 1000 + 700
    [saved] = _saved(workspace)
    assert json.loads(saved.read_text())[499] == "short entry number 499"


async def test_a_value_that_cannot_be_rebuilt_is_spilled_whole(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_opaque")
    text = str(_content(messages, "x_opaque"))
    assert isinstance(_content(messages, "x_opaque"), str) and "tool-output/" in text
    assert json.loads(_saved(workspace)[0].read_text())["text"] == BIG


async def test_a_leaf_below_the_depth_cutoff_is_left_alone_and_the_rest_still_spills(
    tmp_path: Path,
):
    messages, workspace = await _run_tool(tmp_path, "x_deep")
    nested, big, small = cast(list[object], _content(messages, "x_deep"))
    assert "tool-output/" in str(big) and small == "small"
    while isinstance(nested, list):
        nested = cast(list[object], nested)[0]
    assert nested == "deep leaf"
    assert _saved(workspace)[0].read_text() == BIG


async def test_size_is_counted_in_characters_not_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    settings = Settings()
    monkeypatch.setattr("tools.spill.get_settings", lambda: settings)
    messages, workspace = await _run_tool(tmp_path, "x_wide")
    assert cast(Mapping[str, str], _content(messages, "x_wide"))["t"] == "漢" * 15000
    assert _saved(workspace) == []


async def test_a_blocked_workspace_gives_a_preview_without_a_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("tools.spill._SAVE_TIMEOUT_S", 0.1)
    messages, _ = await _run_tool(tmp_path, "x_big", hang=True)
    text = str(_content(messages, "x_big"))
    assert "could not be saved" in text and len(text) < len(BIG)


async def test_an_agent_without_file_tools_gets_a_preview_without_a_path(tmp_path: Path):
    messages, workspace = await _run_tool(
        tmp_path, "x_big", disabled=frozenset({"files_read_file"})
    )
    text = str(_content(messages, "x_big"))
    assert "/home/agent" not in text and "line 0399" in text and len(text) < len(BIG)
    assert _saved(workspace) == []


async def test_a_tool_return_keeps_its_content_and_metadata(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_returned")
    [part] = _returns(messages, "x_returned")
    assert "tool-output/" in str(part.content)
    assert vars(part)["metadata"] == {"k": 1}
    assert _saved(workspace)[0].read_text() == BIG
    side = [
        p.content
        for m in messages
        if isinstance(m, ModelRequest)
        for p in m.parts
        if isinstance(p, UserPromptPart)
    ]
    assert "a side note" in side


@pytest.mark.parametrize("category", [c for c in PERSONAL if c != "external"])
async def test_personal_categories_are_not_spilled(tmp_path: Path, category: str):
    messages, workspace = await _run_tool(tmp_path, f"{category}_read")
    assert _content(messages, f"{category}_read") == BIG
    assert _saved(workspace) == []


async def test_an_oversized_external_result_is_cut_and_never_written_to_scratch(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "external_read")
    text = str(_content(messages, "external_read"))
    assert "line 0000" in text and "line 0399" in text and "line 0200" not in text
    assert "characters omitted" in text and "may hold personal data" in text
    assert len(text) < len(BIG)
    assert not (workspace / "tool-output").exists()


async def test_an_oversized_untrusted_external_result_stays_fenced_when_cut(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "external_page")
    text = str(_content(messages, "external_page"))
    assert _one_fence(text) and "characters omitted" in text
    assert not (workspace / "tool-output").exists()


async def test_a_file_read_is_not_spilled(tmp_path: Path):
    workspace = ScratchDirs(tmp_path).path("c1")
    workspace.mkdir()
    _ = (workspace / "big.txt").write_text(BIG)
    messages, _ = await _run_tool(
        tmp_path, "files_read_file", {"path": "~/session/big.txt", "limit": 400}
    )
    assert "line 0399" in str(_content(messages, "files_read_file"))
    assert not (workspace / "tool-output").exists()


async def test_a_nested_call_gets_the_full_value_and_the_scripts_result_is_spilled(
    tmp_path: Path,
):
    messages, workspace = await _run_tool(tmp_path, RUN_CODE, {"code": "r = await x_big()\nlen(r)"})
    assert str(len(BIG)) in str(_content(messages, RUN_CODE))
    assert _saved(workspace) == []

    messages, workspace = await _run_tool(tmp_path / "again", RUN_CODE, {"code": "await x_big()"})
    [part] = _returns(messages, RUN_CODE)
    [saved] = _saved(workspace)
    assert BIG in saved.read_text()
    assert "tool-output/" in str(part.content)
    assert cast(Mapping[str, object], vars(part)["metadata"])["code_mode"] is True


async def test_a_script_that_called_personal_data_is_not_spilled(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, RUN_CODE, {"code": "await mail_read()"})
    assert BIG in str(_content(messages, RUN_CODE))
    assert _saved(workspace) == []


async def test_a_script_that_called_only_external_tools_is_cut_and_not_saved(tmp_path: Path):
    messages, workspace = await _run_tool(
        tmp_path, RUN_CODE, {"code": "await x_small()\nawait external_read()"}
    )
    text = str(_content(messages, RUN_CODE))
    assert "characters omitted" in text and len(text) < len(BIG)
    assert "not saved" in text
    assert _saved(workspace) == []


async def test_a_script_that_called_external_and_another_personal_tool_is_not_cut(
    tmp_path: Path,
):
    messages, workspace = await _run_tool(
        tmp_path, RUN_CODE, {"code": "await external_read()\nawait mail_read()"}
    )
    assert BIG in str(_content(messages, RUN_CODE))
    assert _saved(workspace) == []


async def test_a_failed_save_gives_a_preview_without_a_path(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_big", fail=True)
    text = str(_content(messages, "x_big"))
    assert "could not be saved" in text and "/home/agent" not in text
    assert "line 0000" in text and "line 0399" in text and len(text) < len(BIG)
    assert _saved(workspace) == []


async def test_a_sub_agent_thread_spills_into_its_owners_scratch(tmp_path: Path):
    messages, workspace = await _run_tool(tmp_path, "x_big", workspace_key="c1/w7")
    assert "tool-output/" in str(_content(messages, "x_big"))
    assert len(_saved(workspace)) == 1
    assert not ScratchDirs(tmp_path).path("c1/w7").exists()


async def _read_back(
    tmp_path: Path,
    tool: str = "x_big",
    caps: ServiceContainer | None = None,
    project_id: str | None = None,
    read_args: dict[str, object] | None = None,
    *,
    search: str | None = None,
) -> str:
    """The spilled result read back with `files_read_file`, or with `files_grep` for
    ``search`` across the scratch."""
    messages, _ = await _run_tool(tmp_path, tool, caps=caps, project_id=project_id)
    found = re.search(r"/home/agent/session/\S+?\.txt", str(_content(messages, tool)))
    assert found is not None
    path = found.group()
    reading = "files_read_file" if search is None else "files_grep"
    args = (
        {"path": path, "limit": 400, **(read_args or {})}
        if search is None
        else {"pattern": search, "path": "/home/agent/session"}
    )

    async def reader(
        msgs: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if any(isinstance(m, ModelRequest) and _returns([m], reading) for m in msgs):
            yield "done"
        else:
            yield {0: DeltaToolCall(name=reading, json_args=json.dumps(args), tool_call_id="r1")}

    caps = caps or ServiceContainer()
    if caps.get_optional(ScratchDirs) is None:
        caps.add(ScratchDirs(tmp_path))
    agent = build_agent(FunctionModel(stream_function=reader), categories=_categories())
    run = Run(id="t2", kind="chat", owner_id="operator", stream=RunStream())
    deps = RunDeps(
        run=run,
        owner_id="operator",
        permission="full",
        caps=caps,
        conversation_id="c1",
        project_id=project_id,
    )
    async with agent.iter("go", deps=deps) as agent_run:
        await stream_agent_run(agent_run, run)
    assert agent_run.result is not None
    return str(_content(agent_run.result.all_messages(), reading))


async def test_files_read_file_reads_the_spilled_path_on_a_plain_thread(tmp_path: Path):
    assert "line 0399" in await _read_back(tmp_path)


async def test_files_read_file_reads_a_structured_leafs_file(tmp_path: Path):
    assert "line 0399" in await _read_back(tmp_path, "x_record")


async def test_files_read_file_reads_the_spilled_path_on_a_project_thread(tmp_path: Path):
    from core.db import init_db, make_engine
    from core.vault import Vault
    from services.home.changes import ThreadChanges
    from services.home.leases import WriteLeases
    from services.projects.store import ProjectStore
    from services.settings_store import SettingsStore

    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    projects = ProjectStore(engine, vault, SettingsStore(engine))
    root = tmp_path / "api"
    root.mkdir()
    created = await projects.create("operator", "api", str(root))
    caps = ServiceContainer()
    caps.add(projects)
    caps.add(WriteLeases(engine, ttl_s=3600))
    caps.add(ThreadChanges(engine, vault))
    assert "line 0399" in await _read_back(tmp_path / "ws", caps=caps, project_id=created.id)


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("web_fetch--toolu_01.untrusted.txt", "saved output of web_fetch"),
        ("toolu_01AB-1a2b3c4d.untrusted.txt", "saved tool output"),
    ],
)
def test_a_saved_output_is_attributed_only_to_a_tool_its_name_holds(name: str, source: str):
    assert spill_source(f"tool-output/{name}") == source
