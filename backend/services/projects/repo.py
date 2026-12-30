"""The git primitives every worktree operation is built out of.

One invocation, the commit identity, the branch namespace, and the commit that must
happen before anything reads a branch. Split from ``worktree.py`` so forking
(``fork.py``) can import them without a cycle.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from core.config import get_settings
from services.home.within import read_within
from services.projects.own_git import NO_OWN_GIT, OWN_GITS, own_git_now
from services.sandbox.gitenv import (
    COMMIT_EMAIL,
    COMMIT_NAME,
    GIT_ARG_PINS,
    host_git_env,
)
from services.sandbox.gitfence import GitFenceError, Scope, run_fenced, safe_path

logger = logging.getLogger(__name__)

#: Branch namespace, one branch per worktree conversation.
BRANCH_PREFIX = "heph/"

#: The identity of every commit this layer makes: the chassis committing for the agent.
AUTHOR = ("-c", f"user.name={COMMIT_NAME}", "-c", f"user.email={COMMIT_EMAIL}")


class WorktreeError(Exception):
    """A git operation failed, with git's own message."""


@dataclass(frozen=True)
class WorktreeState:
    path: Path
    branch: str
    base_ref: str


def branch_for(conversation_id: str) -> str:
    return f"{BRANCH_PREFIX}{conversation_id}"


def child_branch_for(conversation_id: str, delegation_id: str) -> str:
    """The branch a delegated child works on, beside its parent's rather than under it.

    A dash, not a slash: git stores a branch as a file under ``refs/heads``, so
    ``heph/<conv>/<delegation>`` cannot coexist with the parent's ``heph/<conv>``.
    """
    return f"{branch_for(conversation_id)}-{delegation_id}"


#: Flags every host `git diff` carries, whatever config or `.gitattributes` says: no external
#: diff or textconv driver runs, and paths keep the `a/` and `b/` that `git apply` strips.
_DIFF_PINS = ("--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/")
#: More than a `gitdir` or `commondir` pointer file ever holds.
_POINTER_MAX_BYTES = 4096


def linked_git_dir(root: Path, tree: Path) -> Path | None:
    """The admin directory ``root`` keeps for its linked worktree at ``tree``, or None.

    Found from the root's side: a worktree's own `.git` file is writable by whatever runs in
    the worktree, and a redirected one would hand git a config its author wrote.
    """
    common = common_dir(root)
    return admin_dir(common, tree) if common is not None else None


def admin_dir(common: Path, tree: Path) -> Path | None:
    """The entry under ``common``'s `worktrees/` whose `gitdir` names ``tree``, or None."""
    admin = common / "worktrees"
    if not admin.is_dir():
        return None
    want = (tree.resolve() / ".git").resolve()
    for entry in admin.iterdir():
        if entry.is_symlink() or not entry.is_dir():
            continue
        # The VM writes in the admin folders: a FIFO here must not hold the read.
        found = read_within(entry, "gitdir", limit=_POINTER_MAX_BYTES)
        if found is None:
            continue
        points_at = found[0].decode("utf-8", errors="replace").strip()
        # `worktree.useRelativePaths` writes the path relative to the admin entry.
        if (entry / points_at).resolve() == want:
            return entry
    return None


def forget_missing_worktree(root: Path, tree: Path) -> None:
    """Drop ``root``'s registration of a linked worktree at ``tree`` whose checkout is gone.

    `git worktree prune` can't do this: the fence hides every other worktree's folder on
    Linux, so git would unregister the live ones too.
    """
    if (tree / ".git").exists():
        return
    entry = linked_git_dir(root, tree)
    if entry is not None:
        shutil.rmtree(entry, ignore_errors=True)


def common_dir(root: Path) -> Path | None:
    """The git directory ``root``'s worktrees register under: its own `.git`, or, when the
    operator's project is itself a linked worktree or a submodule, the one it links to.
    None when the root's `.git` is not the one recorded: the agent may have rewritten it
    to point elsewhere on the host."""
    own = own_git_now(root)
    recorded = OWN_GITS.recorded(root)
    if recorded is not None and own != recorded:
        return None
    if own.kind == "dir":
        return root / ".git"
    git_dir = gitlink_dir(root)
    return _expected_common(git_dir) if git_dir is not None else None


def gitlink_dir(root: Path) -> Path | None:
    """Where ``root``'s `.git` file points, or None when it is no gitlink. Trusted only as
    far as its text is: :func:`common_dir` and the fence compare it with the record."""
    own = own_git_now(root)
    if own.kind != "file" or own.text is None:
        return None
    text = own.text.decode("utf-8", errors="replace").strip()
    if not text.startswith("gitdir:"):
        return None
    return (root / text.removeprefix("gitdir:").strip()).resolve()


def _expected_common(git_dir: Path) -> Path | None:
    """The common directory of the git directory a gitlink names: itself, or for a linked
    worktree's admin entry the repository it sits in. Its `commondir` file is only
    compared with that: one naming anywhere else gives None."""
    found = read_within(git_dir, "commondir", limit=_POINTER_MAX_BYTES)
    if found is None:
        return git_dir
    expected = git_dir.parent.parent
    pointed = (git_dir / found[0].decode("utf-8", errors="replace").strip()).resolve()
    if git_dir.parent.name != "worktrees" or pointed != expected.resolve():
        return None
    return expected


def _location(tree: Path, root: Path | None) -> tuple[str, ...] | None:
    """The `--git-dir`/`--work-tree` pair for ``tree``, or None when it can't be trusted.

    A tree under the worktrees directory is a linked worktree and resolves only through
    ``root``. Any other tree is the operator's: an explicit pair when its `.git` is a
    directory or it sits inside a repository (:func:`enclosing_repository`), git's own
    discovery otherwise (a submodule or their own linked worktree, or no repository yet).
    """
    if root is not None and tree.resolve() != root.resolve():
        git_dir = linked_git_dir(root, tree)
        if git_dir is None:
            return None
        return (f"--git-dir={git_dir}", f"--work-tree={tree}")
    if tree.resolve().is_relative_to(get_settings().worktrees_dir):
        return None
    if (tree / ".git").is_dir():
        return (f"--git-dir={tree / '.git'}", f"--work-tree={tree}")
    outer = enclosing_repository(tree)
    if outer is not None:
        git_dir = outer / ".git" if own_git_now(outer).kind == "dir" else gitlink_dir(outer)
        if git_dir is not None:
            return (f"--git-dir={git_dir}", f"--work-tree={outer}")
    return ()


def enclosing_repository(tree: Path) -> Path | None:
    """The nearest folder above ``tree`` holding a `.git`, when ``tree`` has none of its
    own: a project that is a subfolder of the operator's repository. Found without git."""
    if own_git_now(tree).kind != "none":
        return None
    return next((p for p in tree.resolve().parents if own_git_now(p).kind != "none"), None)


def agent_made_repository(root: Path) -> bool:
    """Whether ``root`` holds a `.git` although it had none when a machine mounted it: one
    the agent made, which the backend's git never runs on, kept or not."""
    recorded = OWN_GITS.recorded(root)
    return recorded is not None and recorded.kind in NO_OWN_GIT and own_git_now(root).kind != "none"


def _untrusted_config(tree: Path, root: Path | None, location: tuple[str, ...]) -> str | None:
    """Why git must not run here, or None. Each case is config the agent could write,
    whose filters and helpers git would run:

    - any root while the recorded `.git` identities can't be read;
    - a root `.git` that appeared or changed while a machine had the folder mounted;
    - any git, `init` included, in a root that had no `.git` when a machine mounted it
      that still does, unless it sits inside a repository named explicitly: git would
      take up one made a moment before it runs;
    - a linked worktree of a repository that reads per-worktree config, which lives in
      the admin folder the agent can write.

    A project inside a repository is checked as that repository too.
    """
    checked = root if root is not None else tree
    if OWN_GITS.unreadable is not None:
        return OWN_GITS.unreadable
    outer = enclosing_repository(checked)
    for place in (checked, *([outer] if outer is not None else [])):
        if agent_made_repository(place):
            return (
                f"the git repository at {place} was made inside the agent's computer, and "
                + "the backend's git never runs on one made there; `git` in the shell "
                + "works in it once the operator has kept it"
            )
        if not OWN_GITS.intact(place):
            return (
                f"the git repository at {place} was replaced or changed while the agent "
                + "worked, so the backend's git does not run there until it is put back"
            )
    recorded = OWN_GITS.recorded(checked)
    if outer is None and recorded is not None and recorded.kind in NO_OWN_GIT:
        return (
            f"{checked} has no git repository, and the backend's git does not make one "
            + "in a folder the agent's computer has mounted"
        )
    linked = root is not None and tree.resolve() != root.resolve()
    if linked and "--git-dir=" in " ".join(location):
        common = common_dir(root) if root is not None else None
        if common is not None and _reads_worktree_config(common):
            return (
                f"{tree}'s repository reads per-worktree config (extensions.worktreeConfig), "
                + "which the agent can write in a worktree"
            )
    return None


_WORKTREE_CONFIG_ON = re.compile(r"(?im)^\s*worktreeconfig\s*=\s*(true|yes|on|1)\s*$")


def _reads_worktree_config(common: Path) -> bool:
    """Whether the repository's own config (bound read-only, the operator's) turns on
    per-worktree config."""
    try:
        text = (common / "config").read_text(errors="replace")
    except OSError:
        return False
    return _WORKTREE_CONFIG_ON.search(text) is not None


def _subcommand_at(args: tuple[str, ...]) -> int:
    """Where the subcommand sits in ``args``, past any leading ``-c key=value`` pairs."""
    i = 0
    while i < len(args) and args[i] == "-c":
        i += 2
    return i


def _with_diff_pins(args: tuple[str, ...]) -> tuple[str, ...]:
    """``args`` with :data:`_DIFF_PINS` after the subcommand when it is `diff`."""
    i = _subcommand_at(args)
    if i < len(args) and args[i] == "diff":
        return (*args[: i + 1], *_DIFF_PINS, *args[i + 1 :])
    return args


async def run_git(
    tree: Path,
    *args: str,
    root: Path | None = None,
    reads: Sequence[Path] = (),
    writes: Sequence[Path] = (),
    index: Path | None = None,
) -> tuple[int, str, str]:
    """One git invocation in ``tree`` with a fixed argv and no shell, so a project path is
    never word-split or interpolated, inside the git fence.

    ``index`` replaces the tree's own index, so a call can stage without touching what the
    agent staged; its folder must be among ``writes``, since git locks beside it.

    ``root`` is the project a linked worktree belongs to, and is required for one: the git
    directory is read from the root's side (:func:`linked_git_dir`). ``reads`` and
    ``writes`` are the paths outside the repository the call needs, computed by the
    platform and existing already (a patch file, a new worktree's folder); nothing in
    ``args`` widens the fence, since a commit message or branch name can be the agent's.
    A tree that can't be placed, or a missing one, returns a failed call rather than
    raising, since the operator can move a project directory at any time and callers
    handle "git said no".
    """
    # Off the event loop: placing a linked worktree scans the root's admin directories.
    location = await asyncio.to_thread(_location, tree, root)
    if location is None:
        return 1, "", f"{tree} is not a worktree this project registered"
    refusal = await asyncio.to_thread(_untrusted_config, tree, root, location)
    if refusal is not None:
        return 1, "", refusal
    env = host_git_env(os.environ)
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    common: Path | None = None
    if root is not None and tree.resolve() != root.resolve():
        # A worktree's admin directory is writable from the VM, so its `commondir` file
        # could point git at a config the agent wrote; the root's own git dir is pinned.
        common = await asyncio.to_thread(common_dir, root)
        if common is not None:
            env["GIT_COMMON_DIR"] = str(common)
    try:
        scope = await asyncio.to_thread(_scope, tree, root, common, reads, writes)
        code, out, err = await run_fenced(
            (*GIT_ARG_PINS, *location, *_with_diff_pins(args)), scope, env
        )
    except GitFenceError as exc:
        return 1, "", f"host git did not run: {exc}"
    except OSError as exc:
        return 1, "", f"{tree} is not reachable: {exc}"
    at = _subcommand_at(args)
    if args[at : at + 1] == ("worktree",):
        await asyncio.to_thread(_drop_emptied, writes)
        if args[at + 1 : at + 2] == ("remove",) and await asyncio.to_thread(_gone, tree, writes):
            code = 0
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _inside(path: Path, base: Path) -> bool:
    real = Path(os.path.realpath(path))
    return real != Path(os.path.realpath(base)) and real.is_relative_to(os.path.realpath(base))


def _repository(
    tree: Path, root: Path | None, common: Path | None
) -> tuple[list[Path], list[Path]]:
    """The git directories a call in ``tree`` writes, and the work tree it only reads when
    ``tree`` is a subfolder of it, from trusted state only.

    A linked worktree's are the root's pinned common directory and the admin entry inside
    it; a checkout's own `.git` folder must lie inside it; a gitlink is the recorded one
    (:func:`_untrusted_config`), and its `commondir` is only compared with what it must be.
    A pointer file that names anywhere else refuses the call rather than widening it.

    Raises:
        GitFenceError: The git directory isn't where it must be.
    """
    real_tree = tree.resolve()
    if root is not None and real_tree != root.resolve():
        admin = linked_git_dir(root, tree)
        if common is None or admin is None or not _inside(admin, common / "worktrees"):
            raise GitFenceError(f"{tree}'s git directory is not one its project registered")
        return [admin, common], []
    holder = real_tree
    if own_git_now(tree).kind == "none":
        outer = enclosing_repository(tree)
        if outer is None:
            return [], []
        holder = outer
    own = own_git_now(holder)
    beside = [holder] if holder != real_tree else []
    if own.kind == "dir":
        if not _inside(holder / ".git", holder):
            raise GitFenceError(f"{holder}/.git leads outside the checkout")
        return [holder / ".git"], beside
    git_dir = gitlink_dir(holder) if own.kind == "file" else None
    common_of = _expected_common(git_dir) if git_dir is not None else None
    if git_dir is None or common_of is None:
        raise GitFenceError(f"{holder}/.git is neither a repository nor a gitlink git can follow")
    return [git_dir, common_of], beside


def _scope(
    tree: Path,
    root: Path | None,
    common: Path | None,
    reads: Sequence[Path],
    writes: Sequence[Path],
) -> Scope:
    """What a call may touch: ``tree`` and its git directories (:func:`_repository`) and
    the paths the platform named. Every other path under the operator's home, the data
    dir and the machine's other user folders is unreadable."""
    dirs, beside = _repository(tree, root, common)
    settings = get_settings()
    return Scope(
        cwd=safe_path(tree),
        writable=tuple(safe_path(p) for p in (tree, *dirs, *writes)),
        readable=tuple(safe_path(p) for p in (*beside, *reads)),
        denied=tuple(safe_path(p) for p in (Path.home(), settings.data_dir)),
    )


def _drop_emptied(writes: Sequence[Path]) -> None:
    """Removes a worktree folder a `worktree` call left empty: inside the fence the folder
    is a mount point on Linux, which git can empty but not remove."""
    for path in writes:
        if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
            with contextlib.suppress(OSError):
                path.rmdir()


def _gone(root: Path, trees: Sequence[Path]) -> bool:
    """Whether every one of ``trees`` is off the disk and out of ``root``'s registrations.
    A `worktree remove` that did both still fails when it couldn't remove a mount point."""
    return bool(trees) and all(
        not tree.exists() and linked_git_dir(root, tree) is None for tree in trees
    )


async def run_git_ok(
    tree: Path,
    *args: str,
    root: Path | None = None,
    reads: Sequence[Path] = (),
    writes: Sequence[Path] = (),
    index: Path | None = None,
) -> str:
    code, out, err = await run_git(tree, *args, root=root, reads=reads, writes=writes, index=index)
    if code != 0:
        raise WorktreeError((err or out).strip() or f"git {' '.join(args)} failed")
    return out


#: Interpreter and tool caches a run leaves behind, kept out of every commit even when the
#: project's own `.gitignore` doesn't cover them. Build output stays in: a project may track it.
_NEVER_STAGED = tuple(
    f":(exclude,glob){pattern}"
    for pattern in (
        "**/__pycache__/**",
        "**/*.pyc",
        "**/*.pyo",
        "**/.pytest_cache/**",
        "**/.mypy_cache/**",
        "**/.ruff_cache/**",
    )
)


_VERBS = {"A": "Added", "M": "Changed", "D": "Deleted", "R": "Renamed", "C": "Copied"}


def describe_changes(label: str, name_status: str) -> tuple[str, str]:
    """A commit subject naming the files ``git diff --name-status -z`` lists, and a body
    with one line per file. ``-z`` keeps a non-ASCII path unquoted."""
    rows: list[tuple[str, str]] = []
    fields = iter(name_status.split("\0"))
    for status in fields:
        if not status:
            continue
        # A rename or copy carries its source path before the destination.
        paths = [next(fields, "") for _ in range(2 if status[:1] in "RC" else 1)]
        rows.append((status[:1], paths[-1]))
    names = [Path(path).name for _, path in rows]
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    subject = f"{label}: {shown}" if shown else label
    body = "\n".join(f"{_VERBS.get(status, status)} {path}" for status, path in rows)
    return subject, body


async def stage_all(path: Path, *, root: Path, index: Path | None = None) -> None:
    """Stage every change in ``path`` except new cache files, into ``index`` when given."""
    writes = () if index is None else (index.parent,)
    # Tracked files first, cache or not, so a branch that already tracks one ends clean.
    # No pathspec: `-- .` fails in a tree that tracks nothing yet.
    _ = await run_git_ok(path, "add", "-u", root=root, writes=writes, index=index)
    _ = await run_git_ok(
        path, "add", "-A", "--", ".", *_NEVER_STAGED, root=root, writes=writes, index=index
    )


async def commit_worktree(path: Path, *, root: Path, message: str | None = None) -> bool:
    """Stage and commit every change in ``path``, a worktree of ``root`` or ``root`` itself,
    except new cache files, or return False if it was clean or isn't there.

    Raises ``WorktreeError`` when staging fails (a VM git holding `index.lock`, say): a
    snapshot that staged nothing would let a merge land without the agent's last edits.
    A refused commit is only logged. `.hephaestus/` ignores itself, so the agent's staged
    attachments and skill bundles never reach the operator's diff.
    """
    if not (path / ".git").exists():
        return False
    await stage_all(path, root=root)
    # Exits 0 when nothing is staged.
    clean, _, _ = await run_git(path, "diff", "--cached", "--quiet", root=root)
    if clean == 0:
        return False
    _, staged, _ = await run_git(path, "diff", "--cached", "--name-status", "-z", root=root)
    subject, body = describe_changes(message or "Agent changes", staged)
    code, out, err = await run_git(path, *AUTHOR, "commit", "-m", subject, "-m", body, root=root)
    if code != 0:
        logger.warning("worktree: could not commit %s: %s", path, (err or out).strip())
        return False
    return True
