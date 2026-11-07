"""The sandbox value types: paths kept inside a root, and what a run reports."""

from __future__ import annotations

from pathlib import Path

import pytest

from services.sandbox import SandboxError, SandboxResult
from services.sandbox.base import contained_file, contained_path


def test_contained_path_resolves_inside_the_root(tmp_path: Path):
    assert contained_path(tmp_path, "a/b.txt") == tmp_path.resolve() / "a" / "b.txt"


@pytest.mark.parametrize("relpath", ["../escape", "a/../../escape", "/etc/passwd"])
def test_contained_path_refuses_an_escape(tmp_path: Path, relpath: str):
    with pytest.raises(SandboxError, match="escapes"):
        _ = contained_path(tmp_path, relpath)


def test_contained_path_refuses_a_symlink_out_of_the_root(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    (root / "link").symlink_to(outside)
    with pytest.raises(SandboxError):
        _ = contained_path(root, "link/x")


def test_contained_file_answers_none_instead_of_raising(tmp_path: Path):
    _ = (tmp_path / "here.txt").write_text("x")
    (tmp_path / "dir").mkdir()
    assert contained_file(tmp_path, "here.txt") == tmp_path.resolve() / "here.txt"
    assert contained_file(tmp_path, "dir") is None
    assert contained_file(tmp_path, "missing.txt") is None
    assert contained_file(tmp_path, "../here.txt") is None
    assert contained_file(tmp_path, "/etc/passwd") is None
    assert contained_file(tmp_path, "") is None
    assert contained_file(tmp_path, "a\0b") is None


def test_result_ok_only_when_clean_exit():
    assert SandboxResult(exit_code=0, stdout="", stderr="").ok
    assert not SandboxResult(exit_code=1, stdout="", stderr="").ok
    assert not SandboxResult(exit_code=0, stdout="", stderr="", timed_out=True).ok
