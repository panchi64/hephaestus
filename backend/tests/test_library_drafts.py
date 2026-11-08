"""Drafts are read and discarded with no link followed, the kind folder's own included:
the agent's computer writes everything under the drafts folder."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.exceptions import NotFoundError
from services.library import FileDrafts, FolderDrafts, LibraryFolders


def _linked_kind(tmp_path: Path) -> tuple[Path, Path]:
    """A drafts folder whose ``skills`` and ``agents`` kinds link to the operator's files."""
    host = tmp_path / "host"
    (host / "secret").mkdir(parents=True)
    _ = (host / "secret" / "SKILL.md").write_text("operator's")
    _ = (host / "notes.md").write_text("operator's")
    drafts = tmp_path / "drafts"
    drafts.mkdir()
    (drafts / "skills").symlink_to(host)
    (drafts / "agents").symlink_to(host)
    return drafts, host


def test_a_linked_kind_folder_lists_reads_and_discards_nothing(tmp_path: Path):
    drafts, host = _linked_kind(tmp_path)
    folders = FolderDrafts(drafts, "skills", max_bytes=1_000_000)
    files = FileDrafts(drafts, "agents", max_bytes=1_000_000)

    assert folders.names() == [] and files.names() == []
    with pytest.raises(NotFoundError):
        _ = folders.read("secret")
    with pytest.raises(NotFoundError):
        _ = files.read("notes")
    with pytest.raises(NotFoundError):
        folders.discard("secret")
    with pytest.raises(NotFoundError):
        files.discard("notes")

    assert (host / "secret" / "SKILL.md").read_text() == "operator's"
    assert (host / "notes.md").read_text() == "operator's"


def test_ensuring_the_drafts_replaces_a_linked_kind(tmp_path: Path):
    drafts, host = _linked_kind(tmp_path)
    _ = LibraryFolders(tmp_path / "library", drafts).ensure_drafts()
    assert not (drafts / "skills").is_symlink() and (drafts / "skills").is_dir()
    assert (host / "notes.md").exists()


def test_a_draft_folder_reads_and_discards(tmp_path: Path):
    drafts = LibraryFolders(tmp_path / "library", tmp_path / "drafts").ensure_drafts()
    draft = drafts / "skills" / "tea"
    (draft / "refs").mkdir(parents=True)
    _ = (draft / "SKILL.md").write_text("brew")
    _ = (draft / "refs" / "notes.md").write_text("green")
    (draft / "leak.md").symlink_to(tmp_path / "library")
    folders = FolderDrafts(drafts, "skills", max_bytes=1_000_000)

    assert folders.names() == ["tea"]
    assert folders.read("tea") == {"SKILL.md": b"brew", "refs/notes.md": b"green"}
    folders.discard("tea")
    assert folders.names() == []
