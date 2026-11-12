"""File operations under a folder the VM writes: no link followed, no FIFO read."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from services.home.within import LinkRefused, move_in, move_out, read_within, write_file


def test_a_new_file_is_not_executable(tmp_path: Path):
    write_file(tmp_path, "a/new.txt", b"x")
    assert not stat.S_IMODE((tmp_path / "a" / "new.txt").stat().st_mode) & 0o111


def test_moving_out_keeps_files_and_links_as_they_are_and_never_reads_a_fifo(tmp_path: Path):
    root = tmp_path / "root"
    (root / "repo" / "sub").mkdir(parents=True)
    _ = (root / "repo" / "sub" / "f").write_text("kept")
    os.mkfifo(root / "repo" / "pipe")
    (root / "repo" / "link").symlink_to("/etc/passwd")
    target = tmp_path / "quarantine" / "repo"

    move_out(root, "repo", target)

    assert not (root / "repo").exists()
    assert (target / "sub" / "f").read_text() == "kept"
    assert os.readlink(target / "link") == "/etc/passwd"
    # A rename carries it along unopened; a copy across file systems leaves it out.
    assert not (target / "pipe").exists() or stat.S_ISFIFO((target / "pipe").lstat().st_mode)


def test_moving_out_through_a_link_moves_nothing(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    real = tmp_path / "real"
    (real / ".git").mkdir(parents=True)
    (root / "a").symlink_to(real)
    with pytest.raises(LinkRefused):
        move_out(root, "a/.git", tmp_path / "q" / ".git")
    assert (real / ".git").is_dir()


def test_moving_in_refuses_a_folder_swapped_for_a_link(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "a").symlink_to(outside)
    source = tmp_path / "kept"
    source.mkdir()
    with pytest.raises(LinkRefused):
        move_in(source, root, "a/.git")
    assert not (outside / ".git").exists()


def test_a_fifo_is_not_read(tmp_path: Path):
    os.mkfifo(tmp_path / "pipe")
    assert read_within(tmp_path, "pipe") is None
