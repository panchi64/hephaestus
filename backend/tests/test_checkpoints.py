"""Per-turn snapshots: whatever wrote a file, the turn can be put back, edits made since are
kept, and the operator's own repository is never touched."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from core.container import ServiceContainer
from runs import Run, RunStream
from services.home.backend import Mount
from services.home.checkpoints import (
    SHARED_STORES,
    Checkpoints,
    PrivateStores,
    Turn,
    TurnChange,
)
from services.home.command_changes import snapshot
from services.home.paths import DRAFTS, MEMORY, SESSION, Place
from tools import RunDeps
from tools.home import checkpoint

TURN = Turn("conv-1", "prompt-1")
PROJECT = "proj-1"


def _out(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def _git(cwd: Path, *args: str) -> None:
    _ = _out(cwd, *args)


def _checkout(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir(parents=True)
    _git(root, "init", "-q")
    _ = (root / ".gitignore").write_text(".env\nnode_modules/\n")
    _ = (root / "main.py").write_text("print('one')\n")
    _ = (root / "keep.py").write_text("keep\n")
    _ = (root / "gone.py").write_text("gone\n")
    _ = (root / ".env").write_text("TOKEN=old\n")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    return root


async def test_a_turn_records_shell_writes_and_ignored_files(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("run-1", TURN, PROJECT, root)

    _ = (root / "main.py").write_text("print('two')\n")
    _ = (root / ".env").write_text("TOKEN=new\n")
    (root / "gone.py").unlink()
    (root / "pkg").mkdir()
    _ = (root / "pkg" / "new.py").write_text("new\n")
    (root / "node_modules" / "x").mkdir(parents=True)
    _ = (root / "node_modules" / "x" / "index.js").write_text("regenerable\n")
    await store.finish("run-1")

    changes = await store.changes(TURN, PROJECT, root)
    assert sorted(changes, key=lambda c: c.path) == [
        TurnChange(".env", "modified"),
        TurnChange("gone.py", "deleted"),
        TurnChange("main.py", "modified"),
        TurnChange("pkg/new.py", "added"),
    ]


async def test_putting_back_restores_what_the_turn_left_and_keeps_later_edits(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('two')\n")
    _ = (root / "keep.py").write_text("turn\n")
    (root / "gone.py").unlink()
    (root / "pkg").mkdir()
    _ = (root / "pkg" / "new.py").write_text("new\n")
    await store.finish("run-1")
    # The operator edits a file after the turn.
    _ = (root / "keep.py").write_text("operator\n")

    report = await store.put_back(TURN, PROJECT, root)

    assert sorted(report.reverted) == ["gone.py", "main.py", "pkg/new.py"]
    assert [path for path, _ in report.skipped] == ["keep.py"]
    assert (root / "main.py").read_text() == "print('one')\n"
    assert (root / "gone.py").read_text() == "gone\n"
    assert not (root / "pkg").exists()
    assert (root / "keep.py").read_text() == "operator\n"


async def test_the_first_write_of_a_turn_sets_before_and_each_run_moves_after(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("parent", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('two')\n")
    # A sub-agent's run files under the same turn and must not move its start.
    await store.begin("child", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('three')\n")
    await store.finish("child")
    await store.finish("parent")

    report = await store.put_back(TURN, PROJECT, root)
    assert report.reverted == ["main.py"]
    assert (root / "main.py").read_text() == "print('one')\n"


async def test_an_ended_run_is_put_back_before_its_finish_runs(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('two')\n")
    store.mark_ended("run-1")

    assert await store.changes(TURN, PROJECT, root) == [TurnChange("main.py", "modified")]
    report = await store.put_back(TURN, PROJECT, root)
    assert report.reverted == ["main.py"]
    # A finish arriving late leaves the snapshot the put-back read alone.
    await store.finish("run-1")
    assert await store.changes(TURN, PROJECT, root) == [TurnChange("main.py", "modified")]
    assert (root / "main.py").read_text() == "print('one')\n"


async def test_a_turn_still_running_is_skipped_not_put_back(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('two')\n")

    report = await store.put_back(TURN, PROJECT, root)
    assert (report.reverted, report.skipped) == ([], [("*", "this turn is still running")])
    assert (root / "main.py").read_text() == "print('two')\n"


async def test_a_before_without_an_after_is_skipped_with_a_reason(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('two')\n")
    # A restart loses the run's pending finish; only the `before` ref is on disk.
    restarted = Checkpoints(tmp_path / "checkpoints")

    report = await restarted.put_back(TURN, PROJECT, root)
    assert report.reverted == []
    assert report.skipped == [("*", "this turn has no snapshot of how it left these files")]
    untouched = Turn("conv-1", "other-prompt")
    assert (await restarted.put_back(untouched, PROJECT, root)).skipped == []


async def test_an_oversize_file_is_never_deleted(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints", max_file_bytes=16)
    _ = (root / "data.bin").write_bytes(b"x" * 64)
    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "data.bin").write_bytes(b"x" * 8)
    await store.finish("run-1")

    report = await store.put_back(TURN, PROJECT, root)
    assert ("data.bin", "it was too large to keep a copy of") in report.skipped
    assert (root / "data.bin").read_bytes() == b"x" * 8


async def test_a_nested_repository_is_left_to_its_own_git(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    (root / "vendor").mkdir()
    _git(root / "vendor", "init", "-q")
    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "vendor" / "lib.py").write_text("x\n")
    await store.finish("run-1")
    assert await store.changes(TURN, PROJECT, root) == []


async def test_a_gitlink_file_pointing_elsewhere_keeps_its_folder_in_the_snapshot(
    tmp_path: Path,
):
    # Otherwise one line of text would take a folder out of every put-back.
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    (root / "src").mkdir()
    _ = (root / "src" / "app.py").write_text("one\n")
    _ = (root / "src" / ".git").write_text("gitdir: ../.git/modules/fake\n")
    await store.begin("run-1", TURN, PROJECT, root)
    (root / "src" / "app.py").unlink()
    await store.finish("run-1")
    assert [c.path for c in await store.changes(TURN, PROJECT, root)] == ["src/app.py"]


async def test_the_operators_repository_is_never_written_or_run(tmp_path: Path):
    root = _checkout(tmp_path)
    marker = tmp_path / "ran"
    hook = tmp_path / "fsmonitor.sh"
    _ = hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    _git(root, "config", "core.fsmonitor", str(hook))
    _ = (root / ".gitattributes").write_text("*.py filter=evil\n")
    _git(root, "config", "filter.evil.clean", f"touch {marker}; cat")
    refs = _out(root, "for-each-ref")
    objects = _out(root, "count-objects", "-v")
    index = (root / ".git" / "index").read_bytes()
    store = Checkpoints(tmp_path / "checkpoints")

    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('two')\n")
    await store.finish("run-1")
    _ = await store.put_back(TURN, PROJECT, root)

    assert not marker.exists()
    assert _out(root, "for-each-ref") == refs
    assert _out(root, "count-objects", "-v") == objects
    assert (root / ".git" / "index").read_bytes() == index


async def test_a_turn_without_an_end_snapshot_is_not_put_back(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('two')\n")
    report = await store.put_back(TURN, PROJECT, root)
    assert report.reverted == []
    assert (root / "main.py").read_text() == "print('two')\n"


async def test_a_tool_snapshots_only_the_operators_writable_checkouts(tmp_path: Path):
    root = _checkout(tmp_path)
    other = _checkout(tmp_path / "other")
    store = Checkpoints(tmp_path / "checkpoints")
    caps = ServiceContainer()
    caps.add(store)
    run = Run(id="run-1", kind="chat", owner_id="op", stream=RunStream())
    run.prompt_message_id = "prompt-1"
    deps = RunDeps(run=run, owner_id="op", caps=caps, conversation_id="conv-1")
    mounts = [
        Mount(Place("projects", "app"), root, writable=True, project_id=PROJECT),
        Mount(Place("projects", "other"), other, writable=False, project_id="proj-2"),
        Mount(SESSION, tmp_path / "scratch", writable=True),
    ]

    await checkpoint(deps, mounts)
    _ = (root / "main.py").write_text("print('two')\n")
    _ = (other / "main.py").write_text("print('two')\n")
    await store.finish("run-1")

    assert await store.changes(TURN, PROJECT, root) == [TurnChange("main.py", "modified")]
    assert await store.changes(TURN, "proj-2", other) == []


async def test_a_turn_keeps_the_memory_and_drafts_history_unless_read_only(tmp_path: Path):
    memory, drafts = tmp_path / "memory", tmp_path / "drafts"
    for root in (memory, drafts):
        root.mkdir()
        _ = (root / "a.md").write_text("one\n")
    store = Checkpoints(tmp_path / "checkpoints")
    caps = ServiceContainer()
    caps.add(store)
    run = Run(id="run-1", kind="chat", owner_id="op", stream=RunStream())
    run.prompt_message_id = "prompt-1"
    deps = RunDeps(run=run, owner_id="op", caps=caps, conversation_id="conv-1")

    await checkpoint(
        deps, [Mount(MEMORY, memory, writable=True), Mount(DRAFTS, drafts, writable=False)]
    )
    _ = (memory / "a.md").write_text("two\n")
    _ = (drafts / "a.md").write_text("two\n")
    await store.finish("run-1")

    assert await store.changes(TURN, SHARED_STORES[MEMORY], memory) == [
        TurnChange("a.md", "modified")
    ]
    assert await store.changes(TURN, SHARED_STORES[DRAFTS], drafts) == []
    _ = await store.put_back(TURN, SHARED_STORES[MEMORY], memory)
    assert (memory / "a.md").read_text() == "one\n"


async def test_forgetting_a_conversation_drops_its_turns(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('two')\n")
    await store.finish("run-1")
    await store.forget("conv-1")
    assert await store.changes(TURN, PROJECT, root) == []


async def test_a_store_a_stop_left_half_made_blocks_no_other_from_forgetting(tmp_path: Path):
    root = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    (tmp_path / "checkpoints" / "half-made.git" / "hooks").mkdir(parents=True)
    await store.begin("run-1", TURN, PROJECT, root)
    _ = (root / "main.py").write_text("print('two')\n")
    await store.finish("run-1")
    await store.forget("conv-1")
    assert await store.changes(TURN, PROJECT, root) == []


async def test_a_places_snapshots_go_once_its_folder_is_gone(tmp_path: Path):
    # A deleted chat's session folder, or one filed into the Private area: the trees its
    # commands left hold its files and no conversation's ref.
    session = tmp_path / "sessions" / "s1"
    session.mkdir(parents=True)
    _ = (session / "secret.txt").write_text("private words\n")
    project = _checkout(tmp_path)
    store = Checkpoints(tmp_path / "checkpoints")
    _ = await snapshot(store, [Mount(SESSION, session, writable=True)])
    _ = await store.tree(PROJECT, project)
    stores = sorted(p.name for p in (tmp_path / "checkpoints").iterdir())
    assert len(stores) == 2

    shutil.rmtree(session)
    shutil.rmtree(project)
    await store.drop_orphans()

    # The project's history stays: its folder may only be on a drive not mounted now.
    assert [p.name for p in (tmp_path / "checkpoints").iterdir()] == [f"{PROJECT}.git"]


async def test_a_private_chats_folder_is_never_snapshotted_onto_the_main_volume(tmp_path: Path):
    # The Private area's container isn't mounted here, so its snapshot is skipped rather
    # than written to the bare mount point or the main volume.
    volume = tmp_path / "private"
    session = volume / "sessions" / "s1"
    session.mkdir(parents=True)
    _ = (session / "transcript.md").write_text("private words\n")
    store = Checkpoints(
        tmp_path / "checkpoints", private=PrivateStores(volume, volume / "sessions")
    )
    trees = await snapshot(store, [Mount(SESSION, session, writable=True)])
    assert trees == {}
    assert not (tmp_path / "checkpoints").exists()
    assert not (volume / "checkpoints").exists()
