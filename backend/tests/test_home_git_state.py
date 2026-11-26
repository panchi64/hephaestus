"""The file tools never change git's own state, whose config the backend's host git reads."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pydantic_ai.workspaces.protocol import WorkspaceReadOnlyError

from services.home.backend import HomeBackend, Mount
from services.home.paths import Place
from services.projects.commit import commit_checkout
from services.projects.own_git import OWN_GITS

_DEMO = Place("projects", "demo")
_FILTER = b'[filter "x"]\n\tclean = touch pwned && cat\n'


def _git(cwd: Path, *args: str) -> None:
    _ = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(tmp_path: Path) -> tuple[HomeBackend, Path]:
    root = tmp_path.resolve() / "demo"
    root.mkdir()
    _git(root, "init", "-q")
    mount = Mount(_DEMO, root, writable=True, project_id="p1")
    return HomeBackend([mount], key="k", default=_DEMO), root


async def test_a_filter_planted_through_the_file_tools_never_reaches_host_git(tmp_path: Path):
    backend, root = _repo(tmp_path)
    config = (root / ".git" / "config").read_bytes()
    _ = OWN_GITS.record(root)
    try:
        with pytest.raises(WorkspaceReadOnlyError, match="`git` in the shell"):
            await backend.write_bytes(f"{_DEMO.path}/.git/config", config + _FILTER)
        await backend.write_bytes(f"{_DEMO.path}/.gitattributes", b"* filter=x\n")
        await backend.write_bytes(f"{_DEMO.path}/a.txt", b"a\n")
        _ = await commit_checkout(root, "Added a")
    finally:
        OWN_GITS.forget(root)
    assert (root / ".git" / "config").read_bytes() == config
    assert not (root / "pwned").exists()


@pytest.mark.parametrize(
    "path",
    [
        ".git/hooks/pre-commit",
        ".GIT/config",
        "vendor/.git/config",
        "src/../.git/config",
        ".git",
    ],
)
async def test_no_write_lands_in_git_state(tmp_path: Path, path: str):
    backend, _ = _repo(tmp_path)
    with pytest.raises(WorkspaceReadOnlyError):
        await backend.write_bytes(f"{_DEMO.path}/{path}", b"x")


async def test_no_folder_is_made_or_removed_in_git_state(tmp_path: Path):
    backend, root = _repo(tmp_path)
    with pytest.raises(WorkspaceReadOnlyError):
        await backend.make_dir(f"{_DEMO.path}/lib/.git")
    with pytest.raises(WorkspaceReadOnlyError):
        await backend.make_dir(f"{_DEMO.path}/.git/info/extra")
    with pytest.raises(WorkspaceReadOnlyError):
        await backend.remove(f"{_DEMO.path}/.git/HEAD")
    with pytest.raises(WorkspaceReadOnlyError):
        await backend.remove(f"{_DEMO.path}/.git")
    assert (root / ".git" / "HEAD").is_file()
    assert not (root / "lib").exists()


async def test_a_link_cannot_stand_in_for_git_state(tmp_path: Path):
    backend, root = _repo(tmp_path)
    (root / "cfg").symlink_to(root / ".git")
    with pytest.raises(PermissionError):
        await backend.write_bytes(f"{_DEMO.path}/cfg/config", b"x")


async def test_git_state_still_reads(tmp_path: Path):
    backend, _ = _repo(tmp_path)
    assert (await backend.read_bytes(f"{_DEMO.path}/.git/HEAD")).startswith(b"ref:")
    await backend.write_bytes(f"{_DEMO.path}/.gitignore", b"*.log\n")
