"""The sandbox filesystem tools: bound to the run's own workspace, contained to it,
and degrading rather than failing when no sandbox runtime exists.

The tools themselves are `pydantic_ai_harness`'s, so their internals aren't retested
here. What *is* ours is the binding — which directory a given run's call acts on — and
that is exactly what a shared, app-lifetime toolset object could get wrong.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from pydantic_ai import ModelRetry, RunContext, ToolFailed, ToolReturn
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pydantic_ai.workspaces import Workspace

from core.container import ServiceContainer
from core.db import init_db, make_engine
from core.vault import Vault
from runs import Run, RunStream
from services.conversation_view import FILE_DIFF_KEY
from services.home.changes import ThreadChanges
from services.home.leases import WriteLeases
from services.home.paths import Place
from services.home.reads import FileReads
from services.home.scratch import ScratchDirs
from services.library import LibraryFolders
from services.permissions import PermissionLevel
from services.projects.store import ProjectStore
from services.settings_store import SettingsStore
from tools import RunDeps, build_agent_toolsets, harness_events_capability
from tools.files import files_toolset
from tools.home_workspace import home_workspace


def _deps(
    manager: ScratchDirs | None, conversation_id: str, extra: ServiceContainer | None = None
) -> tuple[Run, RunDeps]:
    run = Run(id="t", kind="chat", owner_id="operator", stream=RunStream())
    caps = extra or ServiceContainer()
    if manager is not None and caps.get_optional(ScratchDirs) is None:
        caps.add(manager)
    return run, RunDeps(run=run, owner_id="operator", caps=caps, conversation_id=conversation_id)


# ONE toolset for the whole module, exactly as the app builds one for its whole lifetime.
# That is the invariant worth testing: the category object is shared by every conversation
# while the workspace it acts on is not, and a per-call toolset would quietly pass even if
# the binding were global.
_TOOLSET = build_agent_toolsets({"files": files_toolset()})[0]


async def _call(
    tool: str,
    args: dict[str, object],
    *,
    manager: ScratchDirs | None,
    conversation_id: str = "conv-1",
    caps: ServiceContainer | None = None,
    approved: bool = False,
    delegated: bool = False,
    leases_from: str | None = None,
    permission: PermissionLevel = "auto",
) -> object:
    """Invoke one file tool with exact arguments through the real gated toolset stack.

    Driven directly rather than through a model: these assertions are about what a
    *specific* argument set does, and a `TestModel` synthesizes its own arguments.
    """
    toolset = _TOOLSET
    _run, deps = _deps(manager, conversation_id, caps)
    deps.delegated_approved = delegated
    deps.leases_from = leases_from
    deps.permission = permission
    # Two fields make this stand in for a tool call *inside* a run, both because the harness
    # filesystem tools emit capability events: `emit` refuses a context with no event stream
    # to emit into (a plain list is the shape the library carries), and it refuses an event it
    # cannot attribute to a capability. A real run attributes through `tool_manager`, which a
    # synthetic context has none of, so name the owner directly.
    ctx = RunContext(
        deps=deps,
        workspace=Workspace(home_workspace(deps)),
        model=TestModel(),
        usage=RunUsage(),
        _event_stream_buffer=[],
        _capability=harness_events_capability(),
    )
    ctx.tool_call_approved = approved
    tools = await toolset.get_tools(ctx)
    name = f"files_{tool}"
    return cast(object, await toolset.call_tool(name, args, ctx, tools[name]))


async def _with_project(tmp_path: Path) -> tuple[ServiceContainer, Path, WriteLeases]:
    """Caps holding one registered project, ``~/projects/api``, and the write leases."""
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    projects = ProjectStore(engine, vault, SettingsStore(engine))
    root = tmp_path / "api"
    root.mkdir()
    _ = (root / "README.md").write_text("the api\n")
    _ = await projects.create("operator", "api", str(root))
    leases = WriteLeases(engine, ttl_s=3600)
    caps = ServiceContainer()
    caps.add(projects)
    caps.add(leases)
    caps.add(ThreadChanges(engine, vault))
    return caps, root, leases


async def test_a_sandbox_thread_reads_a_project_only_once_it_holds_it(tmp_path: Path):
    caps, root, leases = await _with_project(tmp_path)
    _ = (root / "CLAUDE.md").write_text("Run the checks with `make check`.\n")
    args: dict[str, object] = {"path": "~/projects/api/README.md"}
    with pytest.raises(ModelRetry, match="no /home/agent/projects/api"):
        _ = await _call("read_file", args, manager=ScratchDirs(tmp_path), caps=caps)
    await leases.lease("operator", "conv-1", Place("projects", "api"))
    read = await _call("read_file", args, manager=ScratchDirs(tmp_path), caps=caps)
    # The first touch of the project carries how to work in it.
    assert "the api" in str(read) and "make check" in str(read)


async def test_in_plan_mode_the_one_file_written_is_the_plan(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    plan: dict[str, object] = {"path": "~/session/plan.md", "content": "# P\n"}
    other: dict[str, object] = {"path": "~/session/notes.md", "content": "x"}

    _ = await _call("write_file", plan, manager=manager, permission="plan")
    with pytest.raises(ToolFailed, match=r"error\[refused\]: in plan mode the one file you write"):
        _ = await _call("write_file", other, manager=manager, permission="plan")

    assert (manager.path("conv-1") / "plan.md").read_text() == "# P\n"
    assert not (manager.path("conv-1") / "notes.md").exists()


async def test_a_listing_with_no_folder_named_is_of_the_threads_own_place(tmp_path: Path):
    caps, _root, _leases = await _with_project(tmp_path)
    manager = ScratchDirs(tmp_path)
    _ = await _call("write_file", {"path": "mine.txt", "content": "x"}, manager=manager, caps=caps)
    listed = str(await _call("list_files", {}, manager=manager, caps=caps))
    assert "mine.txt" in listed and "README.md" not in listed


async def test_a_relative_path_is_inside_the_threads_own_place(tmp_path: Path):
    # A folder of the thread's own named like a group of the home is still its own folder.
    caps, _root, leases = await _with_project(tmp_path)
    await leases.lease("operator", "conv-1", Place("projects", "api"))
    manager = ScratchDirs(tmp_path)
    # With no such folder of its own, it is the home's: models drop the `~/`.
    dropped = await _call(
        "read_file", {"path": "projects/api/README.md"}, manager=manager, caps=caps
    )
    assert "the api" in str(dropped)
    (manager.path("conv-1") / "projects" / "api").mkdir(parents=True)
    args: dict[str, object] = {"path": "projects/api/x.md", "content": "mine"}
    _ = await _call("write_file", args, manager=manager, caps=caps)
    read = await _call(
        "read_file", {"path": "~/session/projects/api/x.md"}, manager=manager, caps=caps
    )
    assert "mine" in str(read)
    with pytest.raises(ModelRetry, match="climbs out"):
        _ = await _call("read_file", {"path": "../projects/api/README.md"}, manager=manager)


async def test_a_write_into_a_project_the_thread_may_only_read_asks_first(tmp_path: Path):
    caps, root, _leases = await _with_project(tmp_path)
    args: dict[str, object] = {"path": "~/projects/api/notes.md", "content": "hi"}
    with pytest.raises(ApprovalRequired):
        _ = await _call("write_file", args, manager=ScratchDirs(tmp_path), caps=caps)
    assert not (root / "notes.md").exists()


async def test_an_approved_write_leases_the_project_to_the_thread(tmp_path: Path):
    caps, root, leases = await _with_project(tmp_path)
    manager = ScratchDirs(tmp_path)
    args: dict[str, object] = {"path": "~/projects/api/notes.md", "content": "hi"}
    _ = await _call("write_file", args, manager=manager, caps=caps, approved=True)
    assert (root / "notes.md").read_text() == "hi"
    assert await leases.held("operator", "conv-1") == {"projects/api"}
    # A write to the operator's own folder is one they can put back.
    changes = await caps.get(ThreadChanges).list("operator", "conv-1")
    assert [(view.path, view.status) for view in changes] == [("notes.md", "added")]
    # The next write in a later run of the thread does not ask again.
    again: dict[str, object] = {"path": "~/projects/api/more.md", "content": "more"}
    _ = await _call("write_file", again, manager=manager, caps=caps)
    assert (root / "more.md").read_text() == "more"


@pytest.mark.parametrize("kind", ["skills", "agents", "plugins", "routines"])
async def test_a_published_file_is_changed_through_a_draft_never_in_place(
    tmp_path: Path, kind: str
):
    folders = LibraryFolders(tmp_path / "library", tmp_path / "drafts")
    published = folders.library / kind / "tidy.md"
    published.parent.mkdir(parents=True)
    _ = published.write_text("as published")
    caps = ServiceContainer()
    caps.add(folders)
    args: dict[str, object] = {"path": f"~/{kind}/tidy.md", "content": "changed"}

    # Not even with an approval: the file is a copy of the sealed store.
    for approved in (False, True):
        with pytest.raises(ToolFailed, match=rf"only publishing changes it[\s\S]*drafts/{kind}"):
            _ = await _call(
                "write_file", args, manager=ScratchDirs(tmp_path), caps=caps, approved=approved
            )

    assert published.read_text() == "as published"


async def test_putting_back_a_write_removes_the_folders_it_created(tmp_path: Path):
    caps, root, _leases = await _with_project(tmp_path)
    args: dict[str, object] = {"path": "~/projects/api/docs/2026/notes.md", "content": "hi"}
    _ = await _call("write_file", args, manager=ScratchDirs(tmp_path), caps=caps, approved=True)
    assert (root / "docs/2026/notes.md").read_text() == "hi"

    projects = caps.get(ProjectStore)
    (project,) = await projects.list("operator")
    report = await caps.get(ThreadChanges).revert(
        "operator", "conv-1", {project.id: Path(project.root_path)}
    )

    assert report.reverted == ["docs/2026/notes.md"]
    assert not (root / "docs").exists()


async def test_a_relative_write_into_an_unmounted_project_asks_to_mount_it(tmp_path: Path):
    caps, root, _leases = await _with_project(tmp_path)
    manager = ScratchDirs(tmp_path)
    args: dict[str, object] = {"path": "projects/api/notes.md", "content": "hi"}
    with pytest.raises(ApprovalRequired):
        _ = await _call("write_file", args, manager=manager, caps=caps)
    _ = await _call("write_file", args, manager=manager, caps=caps, approved=True)
    assert (root / "notes.md").read_text() == "hi"
    assert not (manager.path("conv-1") / "projects").exists()


async def test_a_delegated_agent_cannot_take_write_access(tmp_path: Path):
    caps, root, leases = await _with_project(tmp_path)
    args: dict[str, object] = {"path": "~/projects/api/notes.md", "content": "hi"}
    with pytest.raises(ToolFailed, match=r"error\[refused\].*read-only to you"):
        _ = await _call(
            "write_file",
            args,
            manager=ScratchDirs(tmp_path),
            caps=caps,
            approved=True,
            delegated=True,
        )
    assert not (root / "notes.md").exists()
    assert await leases.held("operator", "conv-1") == set()


async def test_each_conversation_reads_and_writes_its_own_workspace(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    (manager.path("conv-1")).mkdir()
    (manager.path("conv-2")).mkdir()
    _ = (manager.path("conv-1") / "note.txt").write_text("first thread")
    _ = (manager.path("conv-2") / "note.txt").write_text("second thread")

    one = await _call("read_file", {"path": "note.txt"}, manager=manager, conversation_id="conv-1")
    two = await _call("read_file", {"path": "note.txt"}, manager=manager, conversation_id="conv-2")

    # The category object is shared app-wide; the workspace it acts on is not.
    assert "first thread" in str(one)
    assert "second thread" in str(two)


async def test_write_lands_in_the_conversation_workspace(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    _ = await _call("write_file", {"path": "result.txt", "content": "hello"}, manager=manager)
    assert (manager.path("conv-1") / "result.txt").read_text() == "hello"


async def test_an_edit_records_its_diff_for_the_work_log(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    _ = await _call("write_file", {"path": "a.txt", "content": "one\ntwo\n"}, manager=manager)
    args: dict[str, object] = {"path": "a.txt", "old_text": "two", "new_text": "three"}

    result = await _call("edit_file", args, manager=manager)

    assert isinstance(result, ToolReturn)
    metadata = cast(dict[str, str], result.metadata)
    diff = metadata[FILE_DIFF_KEY]
    assert "-two" in diff and "+three" in diff
    assert "Edited" in str(result.return_value)


async def test_a_new_file_diffs_against_nothing(tmp_path: Path):
    manager = ScratchDirs(tmp_path)

    result = await _call("write_file", {"path": "b.txt", "content": "hi\n"}, manager=manager)

    assert isinstance(result, ToolReturn)
    assert "+hi" in cast(dict[str, str], result.metadata)[FILE_DIFF_KEY]


def _tracked() -> ServiceContainer:
    caps = ServiceContainer()
    caps.add(FileReads())
    return caps


async def test_an_edit_of_a_file_never_read_is_refused(tmp_path: Path):
    manager, caps = ScratchDirs(tmp_path), _tracked()
    (manager.path("conv-1")).mkdir(parents=True, exist_ok=True)
    _ = (manager.path("conv-1") / "a.txt").write_text("one\n")
    args: dict[str, object] = {"path": "a.txt", "old_text": "one", "new_text": "two"}

    with pytest.raises(ToolFailed, match=r"error\[refused\].*has not been read"):
        _ = await _call("edit_file", args, manager=manager, caps=caps)
    with pytest.raises(ToolFailed, match=r"error\[refused\].*has not been read"):
        _ = await _call("write_file", {"path": "a.txt", "content": "x"}, manager=manager, caps=caps)

    assert (manager.path("conv-1") / "a.txt").read_text() == "one\n"
    _ = await _call("read_file", {"path": "a.txt"}, manager=manager, caps=caps)
    edited = await _call("edit_file", args, manager=manager, caps=caps)
    assert isinstance(edited, ToolReturn)
    assert (manager.path("conv-1") / "a.txt").read_text() == "two\n"


async def test_an_edit_after_an_outside_change_is_refused_until_read_again(tmp_path: Path):
    manager, caps = ScratchDirs(tmp_path), _tracked()
    _ = await _call("write_file", {"path": "a.txt", "content": "one\n"}, manager=manager, caps=caps)
    _ = (manager.path("conv-1") / "a.txt").write_text("one\noperator\n")
    args: dict[str, object] = {"path": "a.txt", "old_text": "one", "new_text": "two"}

    with pytest.raises(ToolFailed, match=r"error\[refused\].*changed since you last read it"):
        _ = await _call("edit_file", args, manager=manager, caps=caps)

    _ = await _call("read_file", {"path": "a.txt"}, manager=manager, caps=caps)
    _ = await _call("edit_file", args, manager=manager, caps=caps)
    assert (manager.path("conv-1") / "a.txt").read_text() == "two\noperator\n"


async def test_a_new_file_and_one_the_agent_wrote_need_no_read(tmp_path: Path):
    manager, caps = ScratchDirs(tmp_path), _tracked()
    _ = await _call("write_file", {"path": "n.txt", "content": "a\n"}, manager=manager, caps=caps)
    args: dict[str, object] = {"path": "n.txt", "old_text": "a", "new_text": "b"}

    _ = await _call("edit_file", args, manager=manager, caps=caps)

    assert (manager.path("conv-1") / "n.txt").read_text() == "b\n"


async def test_reads_are_per_conversation(tmp_path: Path):
    manager, caps = ScratchDirs(tmp_path), _tracked()
    _ = await _call("write_file", {"path": "a.txt", "content": "one\n"}, manager=manager, caps=caps)
    reads = caps.get(FileReads)
    host = manager.path("conv-1") / "a.txt"

    assert reads.last("conv-1", host) is not None
    assert reads.last("conv-2", host) is None


async def test_a_long_diff_is_cut_at_a_line_and_says_so(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    content = "".join(f"line {n:06d} of a long file\n" for n in range(4000))

    result = await _call("write_file", {"path": "c.txt", "content": content}, manager=manager)

    assert isinstance(result, ToolReturn)
    *lines, note = cast(dict[str, str], result.metadata)[FILE_DIFF_KEY].splitlines()
    assert note.startswith("\\ The rest of the change is cut")
    assert lines[-1].startswith("+line ") and lines[-1].endswith("of a long file")


async def test_a_write_creates_the_folders_it_needs(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    args: dict[str, object] = {"path": "summaries/2026/notes.txt", "content": "hello"}
    _ = await _call("write_file", args, manager=manager)
    assert (manager.path("conv-1") / "summaries/2026/notes.txt").read_text() == "hello"


@pytest.mark.parametrize("glob", ["inventory.py", "*.py", "src/*.py"])
async def test_a_search_glob_without_a_machine_is_read_from_the_searched_folder(
    tmp_path: Path, glob: str
):
    manager = ScratchDirs(tmp_path)
    src = manager.path("conv-1") / "src"
    src.mkdir(parents=True)
    _ = (src / "inventory.py").write_text("def low_stock(items):\n    pass\n")

    result = await _call("grep", {"pattern": "low_stock", "glob": glob}, manager=manager)

    assert "inventory.py" in str(result)
    assert "No matches" not in str(result)


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("list_files", {"path": "~/session/summaries"}),
        ("grep", {"pattern": "x", "path": "~/session/summaries"}),
        ("list_files", {"glob": "*", "path": "summaries"}),
    ],
)
async def test_a_folder_that_does_not_exist_is_said_not_to_exist(
    tmp_path: Path, tool: str, args: dict[str, object]
):
    manager = ScratchDirs(tmp_path)
    manager.path("conv-1").mkdir(exist_ok=True)

    with pytest.raises(ModelRetry) as caught:
        _ = await _call(tool, args, manager=manager)

    message = str(caught.value)
    assert "no such folder" in message and "summaries" in message
    assert "Not a directory" not in message


async def test_a_file_named_as_the_folder_is_said_not_to_be_a_directory(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    work = manager.path("conv-1")
    work.mkdir(exist_ok=True)
    _ = (work / "notes.txt").write_text("hello")
    args: dict[str, object] = {"path": "~/session/notes.txt"}

    with pytest.raises(ModelRetry, match="not a directory") as caught:
        _ = await _call("list_files", args, manager=manager)

    assert "no such folder" not in str(caught.value)


async def test_searching_a_file_named_as_the_folder_searches_that_file(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    work = manager.path("conv-1")
    work.mkdir(exist_ok=True)
    _ = (work / "notes.txt").write_text("hello world\n")

    args: dict[str, object] = {"pattern": "hello", "path": "~/session/notes.txt"}
    found = await _call("grep", args, manager=manager)

    assert "notes.txt" in str(found) and "no such folder" not in str(found)


async def test_paths_outside_the_workspace_are_refused(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    secret = tmp_path / "secret.txt"
    _ = secret.write_text("not the agent's")

    # Refusal is a `ModelRetry`, not a returned string: the model is told to correct the
    # path rather than handed a value it might mistake for the file's contents.
    for path in ("../secret.txt", str(secret)):
        with pytest.raises(ModelRetry) as caught:
            _ = await _call("read_file", {"path": path}, manager=manager)
        assert "not the agent's" not in str(caught.value)


async def test_a_symlink_out_of_the_workspace_is_refused(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    outside = tmp_path / "outside.txt"
    _ = outside.write_text("host side")
    (manager.path("conv-1")).mkdir(exist_ok=True)
    (manager.path("conv-1") / "link.txt").symlink_to(outside)

    # Containment resolves symlinks before authorizing, so a link is not a way out —
    # the case a naive prefix check on the *unresolved* path would miss.
    with pytest.raises(ModelRetry) as caught:
        _ = await _call("read_file", {"path": "link.txt"}, manager=manager)
    assert "host side" not in str(caught.value)


async def test_a_missing_file_fails_the_call_without_spending_retries(tmp_path: Path):
    """A lookup that misses is an answer, not a mistake, so it spends no retries: a model
    checking a few likely names in a row must not end its turn. A failed edit is a
    mistake, and comes back as a retry. The harness returns a missing file as a plain
    result, which would read as a successful read.

    Also pinned: the message names the path in the home, never an absolute host path.
    """
    manager = ScratchDirs(tmp_path)
    (manager.path("conv-1")).mkdir(exist_ok=True)

    with pytest.raises(ToolFailed) as missing:
        _ = await _call("read_file", {"path": "nope.txt"}, manager=manager)
    assert "error: no such file: /home/agent/session/nope.txt" in missing.value.message
    assert str(tmp_path) not in missing.value.message

    with pytest.raises(ModelRetry):
        _ = await _call(
            "edit_file",
            {"path": "nope.txt", "old_text": "a", "new_text": "b"},
            manager=manager,
        )


async def test_no_sandbox_runtime_degrades_instead_of_failing():
    # Fail-closed means the capability is absent, not that the turn dies: the model is
    # told its machine is unavailable and adapts.
    with pytest.raises(ToolFailed, match=r"error\[unavailable\]"):
        _ = await _call("read_file", {"path": "note.txt"}, manager=None)


async def test_reading_materializes_the_workspace_without_the_vm(tmp_path: Path):
    manager = ScratchDirs(tmp_path)
    _ = await _call("list_files", {"path": "."}, manager=manager)
    assert manager.settled_workspace("conv-1") is not None


async def test_a_sub_agent_writes_where_its_parent_may_and_nowhere_new(tmp_path: Path):
    caps, root, leases = await _with_project(tmp_path)
    manager = ScratchDirs(tmp_path)
    write: dict[str, object] = {"path": "~/projects/api/notes.md", "content": "hi"}

    async def child(*, approved: bool = False) -> object:
        return await _call(
            "write_file",
            write,
            manager=manager,
            caps=caps,
            conversation_id="child",
            approved=approved,
            leases_from="parent",
        )

    # Sharing its parent's files, it works under the parent's leases...
    with pytest.raises(ToolFailed, match="read-only to you"):
        _ = await child(approved=True)
    assert not (root / "notes.md").exists()
    await leases.lease("operator", "parent", Place("projects", "api"))
    _ = await child()
    assert (root / "notes.md").read_text() == "hi"
    # ...and an approval inside it never gives it, or its parent, a lease of its own.
    assert await leases.held("operator", "child") == set()
