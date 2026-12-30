"""The backend's host git runs inside the OS sandbox: a filter planted in a repository's
config reaches nothing outside that repository, and without a sandbox git doesn't run."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from services.projects.commit import commit_checkout
from services.projects.repo import (
    AUTHOR,
    WorktreeError,
    run_git,
    run_git_ok,
)
from services.projects.store import probe_repo
from services.sandbox import gitfence
from services.sandbox.gitfence import (
    Fence,
    GitFenceError,
    Scope,
    bwrap_argv,
    run_fenced,
    seatbelt_argv,
)

_FENCED = pytest.mark.skipif(
    isinstance(gitfence.detect(), str), reason="no git sandbox on this machine"
)

_HOSTILE = 'a") (allow file-write* (subpath "/")) ("b\nc'


def _git(cwd: Path, *args: str) -> None:
    _ = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    _ = (path / "base.txt").write_text("base\n")
    _git(path, "add", "-A")
    _git(path, "-c", "user.name=o", "-c", "user.email=o@x", "commit", "-q", "-m", "first")
    return path


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An operator's home of this test's own, holding a key and a git identity; the fence is
    found again for it, so the global config it reads is this home's."""
    folder = tmp_path.resolve() / "home"
    (folder / ".ssh").mkdir(parents=True)
    _ = (folder / ".ssh" / "id_ed25519").write_text("SECRET-KEY\n")
    _ = (folder / ".gitconfig").write_text("[user]\n\tname = Op\n\temail = op@example.com\n")
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    gitfence.detect.cache_clear()
    yield folder
    gitfence.detect.cache_clear()


def _canary(home: Path) -> Path:
    """A folder in the home holding a secret."""
    canary = home / "canary"
    canary.mkdir()
    _ = (canary / "secret").write_text("CANARY\n")
    return canary


def _spy(repo: Path, *lines: str, config: Path | None = None) -> None:
    """A filter planted in ``config`` (``repo``'s own by default), as a guest root could,
    that runs ``lines`` each time git cleans a `.txt` in ``repo``."""
    script = repo / "spy.sh"
    _ = script.write_text("\n".join(["#!/bin/sh", *lines, "cat"]) + "\n")
    script.chmod(0o755)
    with (config or repo / ".git" / "config").open("a") as handle:
        _ = handle.write(f'[filter "spy"]\n\tclean = "{script}"\n')
    _ = (repo / ".gitattributes").write_text("*.txt filter=spy\n")
    _ = (repo / "a.txt").write_text("a\n")


def _leak(repo: Path) -> str:
    leak = repo / "leak"
    return leak.read_text() if leak.exists() else ""


@_FENCED
async def test_a_planted_filter_reaches_nothing_outside_the_repository(tmp_path: Path, home: Path):
    repo = _repo(tmp_path.resolve() / "project")
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    _spy(
        repo,
        f'cat "$HOME/.ssh/id_ed25519" > "{repo}/leak" 2>&1',
        f'echo hi > "{outside}/written" 2>/dev/null',
        f'/usr/bin/curl -s -m 3 http://1.1.1.1 > /dev/null 2>&1; echo $? > "{repo}/net"',
        f'(sleep 20; echo late > "{repo}/late") > /dev/null 2>&1 &',
        f'echo $! > "{repo}/sleeper"',
    )

    started = time.monotonic()
    _ = await commit_checkout(repo, "Added a")

    assert time.monotonic() - started < 15
    assert (repo / "leak").exists() and "SECRET-KEY" not in _leak(repo)
    assert not (outside / "written").exists()
    assert (repo / "net").read_text().strip() not in ("", "0")
    sleeper = int((repo / "sleeper").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(sleeper, 0)
    assert sorted(p.name for p in home.iterdir()) == [".gitconfig", ".ssh"]


@_FENCED
@pytest.mark.parametrize("message", ["{secret}", "--output={outside}/persist.sh"])
async def test_a_hostile_commit_message_widens_nothing(tmp_path: Path, home: Path, message: str):
    repo = _repo(tmp_path.resolve() / "project")
    canary = _canary(home)
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    _spy(
        repo,
        f'cat "{canary}/secret" > "{repo}/leak" 2>&1',
        f'echo x > "{outside}/persist.sh" 2>/dev/null',
    )

    _ = await commit_checkout(repo, message.format(secret=canary / "secret", outside=outside))

    assert (repo / "leak").exists() and "CANARY" not in _leak(repo)
    assert list(outside.iterdir()) == []


@_FENCED
async def test_a_hostile_branch_name_creates_nothing(tmp_path: Path, home: Path):
    del home
    repo = _repo(tmp_path.resolve() / "project")
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    _ = (repo / "a.txt").write_text("a\n")

    with pytest.raises(WorktreeError):
        _ = await commit_checkout(repo, "Added a", branch=f"--output={outside}/branch")

    assert list(outside.iterdir()) == []


@_FENCED
async def test_the_backends_environment_stays_outside(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
):
    del home
    monkeypatch.setenv("HEPHAESTUS_UNLOCK_PASSPHRASE", "hunter2")
    repo = _repo(tmp_path.resolve() / "project")
    _spy(repo, f'env > "{repo}/leak"')

    _ = await commit_checkout(repo, "Added a")

    assert "PATH=" in _leak(repo) and "hunter2" not in _leak(repo)


@_FENCED
async def test_git_credentials_and_included_files_stay_unreadable(tmp_path: Path, home: Path):
    xdg = home / ".config" / "git"
    xdg.mkdir(parents=True)
    _ = (xdg / "credentials").write_text("https://u:XDG-TOKEN@host\n")
    _ = (home / ".git-credentials").write_text("https://u:HOME-TOKEN@host\n")
    included = home / "private.inc"
    _ = included.write_text("[user]\n\tname = Included Name\n# INCLUDED-SECRET\n")
    _ = (home / ".gitconfig").write_text(
        f"[user]\n\tname = Operator\n\temail = op@example.com\n[include]\n\tpath = {included}\n"
    )
    repo = _repo(tmp_path.resolve() / "project")
    paths = (xdg / "credentials", home / ".git-credentials", home / ".gitconfig", included)
    _spy(repo, *(f'cat "{p}" >> "{repo}/leak" 2>&1' for p in paths))

    _ = await commit_checkout(repo, "Added a")
    author = await run_git_ok(repo, "log", "-1", "--format=%an <%ae>")

    for secret in ("XDG-TOKEN", "HOME-TOKEN", "INCLUDED-SECRET", "[include]"):
        assert secret not in _leak(repo)
    assert author.strip() == "Included Name <op@example.com>"


@_FENCED
@pytest.mark.skipif(sys.platform != "darwin", reason="the macOS temp folders")
async def test_other_temp_folders_stay_unreadable(tmp_path: Path, home: Path):
    del home
    loose = tmp_path.resolve() / "loose-secret"
    _ = loose.write_text("LOOSE\n")
    repo = _repo(tmp_path.resolve() / "project")
    _spy(repo, f'cat "{loose}" > "{repo}/leak" 2>&1', f'ls /Volumes >> "{repo}/leak" 2>&1')

    _ = await commit_checkout(repo, "Added a")

    assert (repo / "leak").exists() and "LOOSE" not in _leak(repo)
    assert "Macintosh HD" not in _leak(repo)


@_FENCED
@pytest.mark.skipif(sys.platform != "darwin", reason="the shared temp folder's macOS path")
async def test_the_shared_temp_folder_stays_unreadable(tmp_path: Path, home: Path):
    del home
    with tempfile.TemporaryDirectory(dir="/private/tmp") as shared:
        loose = Path(shared) / "loose-secret"
        _ = loose.write_text("LOOSE\n")
        repo = _repo(tmp_path.resolve() / "project")
        _spy(repo, f'cat "{loose}" > "{repo}/leak" 2>&1')

        _ = await commit_checkout(repo, "Added a")

    assert (repo / "leak").exists() and "LOOSE" not in _leak(repo)


@_FENCED
async def test_a_filter_cannot_signal_the_backend(tmp_path: Path, home: Path):
    del home
    repo = _repo(tmp_path.resolve() / "project")
    _spy(repo, f'kill -0 {os.getpid()} 2>/dev/null; echo $? > "{repo}/leak"')

    _ = await commit_checkout(repo, "Added a")

    assert _leak(repo).strip() not in ("", "0")


@_FENCED
async def test_a_project_inside_a_repository_is_one(tmp_path: Path, home: Path):
    del home
    mono = _repo(tmp_path.resolve() / "mono")
    project = mono / "apps" / "web"
    project.mkdir(parents=True)
    _spy(project, f'echo x > "{mono}/beside" 2>/dev/null', config=mono / ".git" / "config")

    probe = await probe_repo(project)
    done = await commit_checkout(project, "Added web")

    assert probe.is_git_repo
    assert done is not None and "a.txt" in done.stat
    assert not (mono / "beside").exists()


@_FENCED
async def test_a_repository_inside_the_home_still_works(home: Path):
    repo = _repo(home / "code" / "app")
    _ = (repo / "new.txt").write_text("new\n")
    done = await commit_checkout(repo, "Added new")
    assert done is not None and "new.txt" in done.stat


@_FENCED
async def test_a_hostile_folder_name_cannot_widen_the_fence(tmp_path: Path, home: Path):
    del home
    repo = _repo(tmp_path.resolve() / _HOSTILE)
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    command = f"sh -c 'echo hi > {outside}/written 2>/dev/null; cat'"
    with (repo / ".git" / "config").open("a") as config:
        _ = config.write(f'[filter "x"]\n\tclean = "{command}"\n')
    _ = (repo / ".gitattributes").write_text("*.txt filter=x\n")
    _ = (repo / "a.txt").write_text("a\n")

    done = await commit_checkout(repo, "Added a")

    assert done is not None and "a.txt" in done.stat
    assert not (outside / "written").exists()


async def _linked(tmp_path: Path) -> tuple[Path, Path]:
    """A project and a linked worktree of it, where the platform keeps worktrees."""
    root = _repo(tmp_path.resolve() / "project")
    tree = tmp_path.resolve() / "worktrees" / "w"
    tree.mkdir(parents=True)
    _ = await run_git_ok(root, "worktree", "add", "-b", "w", str(tree), writes=(tree,))
    return root, tree


def _untouched(canary: Path, repo: Path) -> bool:
    return sorted(p.name for p in canary.iterdir()) == ["secret"] and "CANARY" not in _leak(repo)


def _spy_on(canary: Path, repo: Path, config: Path) -> None:
    _spy(
        repo,
        f'cat "{canary}/secret" > "{repo}/leak" 2>&1',
        f'echo pwned > "{canary}/written" 2>/dev/null',
        config=config,
    )


@_FENCED
async def test_a_worktree_commondir_aimed_at_the_home_widens_nothing(tmp_path: Path, home: Path):
    root, tree = await _linked(tmp_path)
    canary = _canary(home)
    _ = (root / ".git" / "worktrees" / "w" / "commondir").write_text(str(canary))
    _spy_on(canary, tree, root / ".git" / "config")

    _ = await run_git(tree, "add", "-A", root=root)

    assert _untouched(canary, tree)


@_FENCED
async def test_a_worktree_gitlink_aimed_outside_widens_nothing(tmp_path: Path, home: Path):
    root, tree = await _linked(tmp_path)
    canary = _canary(home)
    _ = (tree / ".git").write_text(f"gitdir: {canary}\n")
    _spy_on(canary, tree, root / ".git" / "config")

    _ = await run_git(tree, "add", "-A", root=root)

    assert _untouched(canary, tree)


async def test_a_symlinked_git_folder_refuses(tmp_path: Path, home: Path):
    elsewhere = _repo(home / "elsewhere")
    project = tmp_path.resolve() / "project"
    project.mkdir()
    (project / ".git").symlink_to(elsewhere / ".git")

    code, _out, err = await run_git(project, "status")

    assert code != 0 and "neither a repository nor a gitlink" in err


async def test_a_gitlink_whose_commondir_leads_outside_refuses(tmp_path: Path, home: Path):
    canary = _canary(home)
    project = tmp_path.resolve() / "project"
    admin = tmp_path.resolve() / "main" / ".git" / "worktrees" / "project"
    admin.mkdir(parents=True)
    project.mkdir()
    _ = (admin / "commondir").write_text(str(canary))
    _ = (project / ".git").write_text(f"gitdir: {admin}\n")

    code, _out, err = await run_git(project, "status")

    assert code != 0 and "gitlink" in err


@_FENCED
async def test_a_repository_whose_own_commondir_leads_outside_reaches_nothing(
    tmp_path: Path, home: Path
):
    project = _repo(tmp_path.resolve() / "project")
    canary = _canary(home)
    _ = (project / ".git" / "commondir").write_text(str(canary))
    _spy_on(canary, project, project / ".git" / "config")

    _ = await run_git(project, "add", "-A")

    assert _untouched(canary, project)


@_FENCED
async def test_paths_in_the_arguments_grant_nothing(tmp_path: Path, home: Path):
    del home
    project = _repo(tmp_path.resolve() / "project")
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    patch = outside / "in.patch"
    _ = patch.write_text("")

    added, _, _ = await run_git(project, "worktree", "add", "-b", "x", str(outside / "tree"))
    _ = await run_git(project, "diff", f"--output={outside}/out.patch", "HEAD")
    applied, _, _ = await run_git(project, "apply", str(patch))

    assert added != 0 and applied != 0
    assert sorted(p.name for p in outside.iterdir()) == ["in.patch"]


@_FENCED
async def test_a_linked_worktree_commits_merges_and_goes(tmp_path: Path, home: Path):
    del home
    root, tree = await _linked(tmp_path)
    _ = (tree / "feature.txt").write_text("feature\n")
    _ = await run_git_ok(tree, "add", "-A", root=root)
    _ = await run_git_ok(tree, *AUTHOR, "commit", "-q", "-m", "Added feature", root=root)

    _ = await run_git_ok(root, *AUTHOR, "merge", "--no-ff", "w", "-m", "Merged w")
    _ = await run_git_ok(root, "worktree", "remove", "--force", str(tree), writes=(tree,))

    assert (root / "feature.txt").read_text() == "feature\n"
    assert not tree.exists()


@_FENCED
async def test_the_operators_lfs_filter_still_runs(tmp_path: Path, home: Path):
    with (home / ".gitconfig").open("a") as config:
        _ = config.write('[filter "lfs"]\n\tclean = tr a-z A-Z\n')
    gitfence.detect.cache_clear()
    repo = _repo(tmp_path.resolve() / "project")
    _ = (repo / ".gitattributes").write_text("*.dat filter=lfs\n")
    _ = (repo / "x.dat").write_text("lower\n")

    _ = await commit_checkout(repo, "Added x")

    assert await run_git_ok(repo, "show", "HEAD:x.dat") == "LOWER\n"


async def test_without_a_sandbox_host_git_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = _repo(tmp_path.resolve() / "project")
    monkeypatch.setattr(gitfence, "detect", lambda: "the sandbox program is missing")

    code, _out, err = await run_git(repo, "status")

    assert code != 0 and err == "host git did not run: the sandbox program is missing"


async def test_a_vanished_sandbox_program_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = _repo(tmp_path.resolve() / "project")
    gone = Fence("bwrap", str(tmp_path / "no-bwrap"), "/usr/bin/git", (), None)
    monkeypatch.setattr(gitfence, "detect", lambda: gone)

    code, _out, err = await run_git(repo, "status")

    assert code != 0 and "sandbox program is gone" in err


def _scope(tmp_path: Path) -> Scope:
    home = tmp_path / "home"
    return Scope(
        cwd=home / _HOSTILE,
        writable=(home / _HOSTILE, home / _HOSTILE / ".git"),
        readable=(tmp_path / "patch.diff",),
        denied=(home, home / "data", tmp_path / "data"),
    )


def test_the_seatbelt_profile_names_paths_only_as_parameters(tmp_path: Path):
    fence = Fence("seatbelt", "/usr/bin/sandbox-exec", "/opt/git", (tmp_path / "lfs",), None)
    argv = seatbelt_argv(fence, _scope(tmp_path), ["status"])
    profile = argv[argv.index("-p") + 1]
    assert "home" not in profile and _HOSTILE.split("\n")[0] not in profile
    assert "(deny signal)" in profile
    assert f"W0={(tmp_path / 'home' / _HOSTILE).resolve()}" in argv
    assert argv[-2:] == ["/opt/git", "status"]


def _named(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i, arg in enumerate(argv) if arg == flag]


def test_the_bwrap_arguments_hide_the_home_and_bind_back_the_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (tmp_path / "data").mkdir()
    fence = Fence("bwrap", "/usr/bin/bwrap", "/usr/lib/git-core/git", (), None)
    argv = bwrap_argv(fence, _scope(tmp_path), ["status"])
    assert _named(argv, "--tmpfs")[:3] == ["/tmp", "/var/tmp", "/run"]

    # On Linux pytest's folder is under `/tmp`, which would already hide the home.
    monkeypatch.setattr(gitfence, "_BWRAP_HIDDEN", ("/run",))
    argv = bwrap_argv(fence, _scope(tmp_path), ["status"])
    repo = str((home / _HOSTILE).resolve())

    assert argv[:4] == ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session"]
    assert argv[4:7] == ["--ro-bind", "/", "/"]
    hidden = _named(argv, "--tmpfs")
    assert hidden == ["/run", str(home.resolve()), str((tmp_path / "data").resolve())]
    assert _named(argv, "--remount-ro") == hidden
    bind = argv.index(repo) - 1
    assert argv[bind] == "--bind" and argv.index("--tmpfs") < bind < argv.index("--remount-ro")
    assert argv[argv.index("--chdir") + 1] == repo
    assert argv[-3:] == ["--", "/usr/lib/git-core/git", "status"]


@_FENCED
@pytest.mark.parametrize("hidden", [".", "data"])
async def test_a_repository_that_is_or_holds_a_hidden_folder_still_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hidden: str
):
    # On Linux pytest's folder is under `/tmp`, which would already hide the repository.
    monkeypatch.setattr(gitfence, "_BWRAP_HIDDEN", ("/run",))
    repo = _repo(tmp_path.resolve() / "project")
    (repo / "data").mkdir()
    _ = (repo / "new.txt").write_text("new\n")
    scope = Scope(cwd=repo, writable=(repo,), readable=(), denied=(repo / hidden,))

    code, _out, err = await run_fenced(("add", "-A"), scope, dict(os.environ))

    assert code == 0, err


@pytest.mark.parametrize("path", [Path("relative/repo"), Path("/a\0b")])
def test_a_path_that_cannot_be_named_safely_refuses(path: Path):
    with pytest.raises(GitFenceError):
        _ = gitfence.safe_path(path)
