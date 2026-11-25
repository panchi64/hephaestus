"""Committing in the operator's checkout through the backend's git."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from services.projects.commit import commit_checkout
from services.projects.repo import WorktreeError


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "api"
    root.mkdir()
    _ = _git(root, "init", "-q", "-b", "main")
    _ = _git(root, "config", "user.name", "Operator")
    _ = _git(root, "config", "user.email", "op@example.com")
    _ = (root / "a.txt").write_text("one\n")
    _ = _git(root, "add", "a.txt")
    _ = _git(root, "commit", "-q", "-m", "Started")
    return root


async def test_named_paths_are_committed_and_the_rest_left_alone(repo: Path):
    _ = (repo / "a.txt").write_text("two\n")
    _ = (repo / "theirs.txt").write_text("the operator's\n")

    done = await commit_checkout(repo, "Changed a", paths=["a.txt"])

    assert done is not None and done.branch == "main" and "a.txt" in done.stat
    assert _git(repo, "log", "-1", "--format=%an %s").strip() == "Operator Changed a"
    assert "?? theirs.txt" in _git(repo, "status", "--porcelain")


async def test_a_new_branch_takes_the_uncommitted_changes_along(repo: Path):
    _ = (repo / "b.txt").write_text("new\n")

    done = await commit_checkout(repo, "Added b", branch="feature/b")

    assert done is not None and done.branch == "feature/b"
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "feature/b"
    assert _git(repo, "log", "main", "-1", "--format=%s").strip() == "Started"


async def test_nothing_to_stage_commits_nothing(repo: Path):
    assert await commit_checkout(repo, "Nothing") is None


async def test_a_bad_branch_name_is_refused(repo: Path):
    with pytest.raises(WorktreeError):
        _ = await commit_checkout(repo, "x", branch="-delete-me")
