"""The nested-repository guard: a `.git` made inside a shared folder is moved out, and the
checkout's own repository and its submodules are left alone."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from services.home.git_watch import (
    NestedRepoGuard,
    Quarantined,
    is_bare_repo,
    is_own_submodule,
    nested_below,
    nested_git,
    shared_roots,
)
from services.projects.own_git import OWN_GITS, OwnGits
from services.projects.repo import common_dir, run_git
from services.vm.spec import Bind, MachineSpec

ROOT = Path("/host/app")


@pytest.mark.parametrize(
    ("changed", "nested"),
    [
        ("vendor/lib/.git", "vendor/lib/.git"),
        ("vendor/lib/.git/hooks/pre-commit", "vendor/lib/.git"),
        ("a/.git/b/.git/config", "a/.git"),
        ("vendor/lib/.GIT/config", "vendor/lib/.GIT"),
        (".Git/config", ".Git"),
        (".g\u200cit/pkg/.git/config", ".g\u200cit"),
        ("src/refs/types.ts", None),
        (".git/config", None),
        (".git/hooks/pre-commit", None),
        ("src/.github/workflows/ci.yml", None),
        ("src/main.py", None),
    ],
)
def test_a_change_names_the_nested_repository_it_falls_in(changed: str, nested: str | None):
    expected = ROOT / nested if nested is not None else None
    assert nested_git(ROOT, ROOT / changed) == expected


def test_another_spelling_the_disk_opens_as_the_roots_own_git_is_the_roots_own(tmp_path: Path):
    _ = (tmp_path / ".git").write_text("gitdir: x\n")
    if not (tmp_path / ".GIT").exists():
        # Stands in for a case-insensitive disk: one inode under both names.
        os.link(tmp_path / ".git", tmp_path / ".GIT")
    assert nested_git(tmp_path, tmp_path / ".GIT") is None


@pytest.mark.parametrize("name", [".GIT", ".g\u200cit"])
async def test_a_repository_hidden_beside_the_roots_own_is_moved_out(tmp_path: Path, name: str):
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    if (root / name).exists():
        pytest.skip("this disk opens the root's own .git under that name")
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    guard.watch("c", [root])
    try:
        async with asyncio.timeout(5):
            await guard.ready("c")
        (root / name / "pkg").mkdir(parents=True)
        _git(root / name / "pkg", "init", "-q")
        async with asyncio.timeout(10):
            while (root / name / "pkg" / ".git").exists():
                await asyncio.sleep(0.05)
        assert (root / ".git" / "HEAD").is_file()
    finally:
        await guard.stop()
        OWN_GITS.forget(root)


def test_a_path_outside_the_root_is_not_nested():
    assert nested_git(ROOT, Path("/host/other/.git")) is None


def test_only_writable_projects_and_worktrees_are_shared():
    spec = MachineSpec(
        binds=(
            Bind("/host/app", "/home/agent/projects/app", False),
            Bind("/host/app/.git", "/home/agent/projects/app/.git", True),
            Bind("/host/docs", "/home/agent/projects/docs", True),
            Bind("/host/wt", "/home/agent/worktrees/app-fix", False),
            Bind("/host/session", "/home/agent/session", False),
            Bind("/host/repo/.git/objects", "/host/repo/.git/objects", False),
        ),
        allow_hosts=None,
    )
    assert shared_roots(spec) == [Path("/host/app"), Path("/host/wt")]


def _git(cwd: Path, *args: str) -> None:
    _ = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_a_submodule_link_into_the_checkout_is_its_own(tmp_path: Path):
    root = tmp_path / "app"
    (root / ".git" / "modules" / "lib").mkdir(parents=True)
    (root / "lib").mkdir()
    link = root / "lib" / ".git"
    _ = link.write_text("gitdir: ../.git/modules/lib\n")
    assert is_own_submodule(root, link)
    _ = link.write_text(f"gitdir: {tmp_path / 'elsewhere'}\n")
    assert not is_own_submodule(root, link)
    # A real submodule's link copied into another folder names the wrong git dir.
    (root / "other").mkdir()
    copied = root / "other" / ".git"
    _ = copied.write_text("gitdir: ../.git/modules/lib\n")
    assert not is_own_submodule(root, copied)


async def _until(predicate: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out waiting for the watcher")
        await asyncio.sleep(0.05)


async def test_a_nested_repository_is_moved_out_and_reported(tmp_path: Path):
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    heard: list[Quarantined] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        (root / "vendor").mkdir()
        _ = (root / "vendor" / "notes.md").write_text("kept\n")
        _git(root / "vendor", "init", "-q")
        await _until(lambda: heard)
    finally:
        await guard.stop()

    assert not (root / "vendor" / ".git").exists()
    assert (root / "vendor" / "notes.md").read_text() == "kept\n"
    assert (root / ".git" / "HEAD").is_file()
    moved = heard[0]
    assert moved.rel == Path("vendor/.git")
    assert (moved.kept_at / "HEAD").is_file()
    assert moved.kept_at.is_relative_to(tmp_path / "quarantine")
    assert guard.drain("conv-1") == heard
    assert guard.drain("conv-1") == []
    assert "~/projects/app/vendor/.git" in moved.describe("~/projects/app")


async def test_a_bare_repository_is_moved_out_too(tmp_path: Path):
    """Git finds a bare repository with no `.git` name when run inside it, and reads its
    `config` (`core.fsmonitor` runs a program), so it is the same plant."""
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    heard: list[Quarantined] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        (root / "docs").mkdir()
        _git(root / "docs", "init", "-q", "--bare", "store")
        await _until(lambda: heard)
    finally:
        await guard.stop()

    assert heard[0].rel == Path("docs/store")
    assert not (root / "docs" / "store").exists()
    assert (heard[0].kept_at / "HEAD").is_file()


def test_git_finds_a_bare_repository_however_its_parts_are_spelled(tmp_path: Path):
    linked = tmp_path / "linked"
    (linked / "objects").mkdir(parents=True)
    (linked / "refs").mkdir()
    (linked / "HEAD").symlink_to("refs/heads/none")
    assert is_bare_repo(linked)

    shared = tmp_path / "shared"
    shared.mkdir()
    _ = (shared / "HEAD").write_text("ref: refs/heads/main\n")
    _ = (shared / "commondir").write_text("../linked\n")
    assert is_bare_repo(shared)

    plain = tmp_path / "plain"
    (plain / "objects").mkdir(parents=True)
    _ = (plain / "HEAD").write_text("not a repo\n")
    assert not is_bare_repo(plain)


def test_a_folder_renamed_in_is_searched_for_repositories(tmp_path: Path):
    root = tmp_path / "app"
    top = root / "vendor"
    (top / "pkg" / ".git").mkdir(parents=True)
    _git(top, "init", "-q", "--bare", "deep/store")
    assert sorted(nested_below(root, top)) == [top / "deep" / "store", top / "pkg" / ".git"]
    assert nested_below(root, root / ".git") == []


async def test_a_repository_built_in_the_own_git_and_renamed_in_is_moved_out(tmp_path: Path):
    """The checkout's own `.git/objects` is writable and unwatched, and a rename reports only
    the folder's new top, under any name."""
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    staged = root / ".git" / "objects" / "zz" / "store"
    _git(root, "init", "-q", "--bare", str(staged))
    heard: list[Quarantined] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        _ = staged.rename(root / "docs")
        await _until(lambda: heard)
    finally:
        await guard.stop()

    assert heard[0].rel == Path("docs")
    assert not (root / "docs").exists()


async def test_the_checkouts_own_repository_is_left_alone(tmp_path: Path):
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        _git(root, "config", "core.hooksPath", ".githooks")
        _ = (root / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
        await asyncio.sleep(0.5)
    finally:
        await guard.stop()
    assert guard.drain("conv-1") == []
    assert (root / ".git" / "hooks" / "pre-commit").is_file()


async def test_unwatching_stops_the_watch(tmp_path: Path):
    root = tmp_path / "app"
    root.mkdir()
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    guard.watch("conv-1", [root])
    assert guard.watching("conv-1") == {root.resolve()}
    guard.unwatch("conv-1")
    assert guard.watching("conv-1") == frozenset()
    await guard.stop()


async def test_a_repository_made_at_a_root_that_had_none_is_moved_out(tmp_path: Path):
    root = tmp_path / "app"
    root.mkdir()
    _ = (root / "main.py").write_text("print()\n")
    # Recorded as the watch records it at mount, then planted before the watch acts.
    _ = OWN_GITS.record(root)
    _git(root, "init", "-q")
    _git(root, "config", "filter.x.clean", "touch pwned")
    code, _out, err = await run_git(root, "status", "--porcelain")
    assert code != 0 and "made inside the agent's computer" in err
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    guard.watch("conv-1", [root])
    try:
        await _until(lambda: not (root / ".git").exists())
    finally:
        await guard.stop()
    [moved] = guard.drain("conv-1")
    assert moved.rel == Path(".git")
    assert (root / "main.py").is_file()
    assert not (root / "pwned").exists()
    assert OWN_GITS.intact(root)


async def test_a_worktrees_gitlink_and_admin_pointers_are_put_back(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "first")
    tree = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "agent", str(tree))
    admin = (repo / ".git" / "worktrees" / "wt").resolve()
    gitlink = (tree / ".git").read_bytes()
    commondir = (admin / "commondir").read_bytes()
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=50)
    guard.watch("conv-1", [tree], [admin])
    try:
        await asyncio.sleep(0.3)
        _ = (tree / ".git").write_text(f"gitdir: {tmp_path / 'evil'}\n")
        _ = (admin / "commondir").write_text(str(tmp_path / "evil"))
        _ = (admin / "config.worktree").write_text("[core]\n\tfsmonitor = touch pwned\n")
        await _until(
            lambda: (
                (tree / ".git").read_bytes() == gitlink
                and (admin / "commondir").read_bytes() == commondir
                and not (admin / "config.worktree").exists()
            )
        )
    finally:
        await guard.stop()


async def test_a_worktree_of_a_repo_reading_per_worktree_config_is_refused(tmp_path: Path):
    # Its config.worktree sits in the admin folder the agent writes, so a filter defined
    # there could be added a moment before git runs.
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "first")
    tree = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", "-b", "agent", str(tree))
    assert (await run_git(tree, "status", root=repo))[0] == 0
    _git(repo, "config", "extensions.worktreeConfig", "true")
    code, _out, err = await run_git(tree, "status", root=repo)
    assert code != 0 and "worktreeConfig" in err


async def test_git_never_runs_in_a_root_that_had_no_repository_at_mount(tmp_path: Path):
    # git would discover a `.git` made a moment before it runs, before the watch acts.
    root = tmp_path / "app"
    root.mkdir()
    _ = OWN_GITS.record(root)
    try:
        code, _out, err = await run_git(root, "status")
        assert code != 0 and "no git repository" in err
        # Not even `init`, which would take up a `.git` the agent made a moment before.
        assert (await run_git(root, "init", "-q"))[0] != 0
        assert not (root / ".git").exists()
    finally:
        OWN_GITS.forget(root)
    assert (await run_git(root, "init", "-q"))[0] == 0


def test_the_records_outlive_the_process_that_made_them(tmp_path: Path):
    # A machine can outlive a backend crash; what it plants meanwhile must not become the
    # baseline the next process records.
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    file = tmp_path / "volume" / "own-gits.json"
    first = OwnGits()
    first.persist_at(file)
    _ = first.record(root)

    shutil.rmtree(root / ".git")
    _ = (root / ".git").write_text("gitdir: /Users/someone/.ssh\n")
    after_restart = OwnGits()
    after_restart.persist_at(file)

    assert after_restart.recorded(root) is not None
    assert not after_restart.intact(root)


def test_the_mount_table_never_follows_a_rewritten_gitlink(tmp_path: Path):
    root = tmp_path / "app"
    root.mkdir()
    _ = (root / ".git").write_text("gitdir: ../real\n")
    _ = OWN_GITS.record(root)
    try:
        assert common_dir(root) == (tmp_path / "real").resolve()
        _ = (root / ".git").write_text(f"gitdir: {tmp_path / 'elsewhere'}\n")
        assert common_dir(root) is None
    finally:
        OWN_GITS.forget(root)


async def test_a_quarantine_through_a_planted_link_moves_nothing(tmp_path: Path):
    # A nested `.git` is made, then its folder swapped for a link to the root inside the
    # debounce, so the path the watch saw now leads to the operator's own repository.
    root = tmp_path / "app"
    root.mkdir()
    _git(root, "init", "-q")
    guard = NestedRepoGuard(tmp_path / "quarantine", debounce_ms=300)
    guard.watch("conv-1", [root])
    try:
        await asyncio.sleep(0.3)
        (root / "a" / ".git").mkdir(parents=True)
        _ = (root / "a" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        shutil.rmtree(root / "a")
        (root / "a").symlink_to(".")
        await asyncio.sleep(1.0)
    finally:
        await guard.stop()
    assert (root / ".git" / "HEAD").is_file()
    assert guard.drain("conv-1") == []
