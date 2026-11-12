"""The git primitives every worktree operation is built out of.

One invocation, the commit identity, the branch namespace, and the commit that must
happen before anything reads a branch. Split from ``worktree.py`` so forking
(``fork.py``) can import them without a cycle.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from core.config import get_settings
from services.home.within import read_within
from services.projects.own_git import OWN_GITS
from services.sandbox.gitenv import (
    COMMIT_EMAIL,
    COMMIT_NAME,
    GIT_ARG_PINS,
    git_config_pins,
)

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


#: Flags every host `git diff` carries: neither an external diff nor a textconv driver
#: runs, whatever config or `.gitattributes` names.
_DIFF_PINS = ("--no-ext-diff", "--no-textconv")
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
        # The VM writes in the admin folders: a FIFO here must not hold the read.
        found = read_within(entry, "gitdir", limit=_POINTER_MAX_BYTES)
        if found is None:
            continue
        points_at = found[0].decode("utf-8", errors="replace").strip()
        # `worktree.useRelativePaths` writes the path relative to the admin entry.
        if (entry / points_at).resolve() == want:
            return entry
    return None


def common_dir(root: Path) -> Path | None:
    """The git directory ``root``'s worktrees register under: its own `.git`, or, when the
    operator's project is itself a linked worktree or a submodule, the one it links to."""
    dot = root / ".git"
    if dot.is_dir():
        return dot
    try:
        text = dot.read_text().strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    git_dir = (root / text.removeprefix("gitdir:").strip()).resolve()
    found = read_within(git_dir, "commondir", limit=_POINTER_MAX_BYTES)
    if found is None:
        return git_dir
    return (git_dir / found[0].decode("utf-8", errors="replace").strip()).resolve()


def _location(tree: Path, root: Path | None) -> tuple[str, ...] | None:
    """The `--git-dir`/`--work-tree` pair for ``tree``, or None when it can't be trusted.

    A tree under the worktrees directory is a linked worktree and resolves only through
    ``root``. Any other tree is the operator's: an explicit pair when its `.git` is a
    directory, git's own discovery otherwise (a submodule or their own linked worktree).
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
    return ()


def _untrusted_config(
    tree: Path, root: Path | None, location: tuple[str, ...], *, initialising: bool
) -> str | None:
    """Why git must not run here, or None. Each case is config the agent could write,
    whose filters and helpers git would run:

    - a root `.git` that appeared or changed while a machine had the folder mounted;
    - any git in a root that had no `.git` when the machine started, since git would
      discover one made a moment before it runs (``initialising`` is the operator's own
      `git init`);
    - a linked worktree of a repository that reads per-worktree config, which lives in
      the admin folder the agent can write.
    """
    checked = root if root is not None else tree
    if not OWN_GITS.intact(checked):
        return (
            f"the git repository at {checked} appeared or changed while the agent worked; "
            + "the operator keeps it before git runs there"
        )
    recorded = OWN_GITS.recorded(checked)
    if recorded is not None and recorded.kind == "none" and not initialising:
        return f"{checked} had no git repository when its machine started"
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


def _subcommand(args: tuple[str, ...]) -> str | None:
    i = _subcommand_at(args)
    return args[i] if i < len(args) else None


def _with_diff_pins(args: tuple[str, ...]) -> tuple[str, ...]:
    """``args`` with :data:`_DIFF_PINS` after the subcommand when it is `diff`."""
    i = _subcommand_at(args)
    if i < len(args) and args[i] == "diff":
        return (*args[: i + 1], *_DIFF_PINS, *args[i + 1 :])
    return args


async def run_git(tree: Path, *args: str, root: Path | None = None) -> tuple[int, str, str]:
    """One git invocation in ``tree`` with a fixed argv and no shell, so a project path is
    never word-split or interpolated.

    ``root`` is the project a linked worktree belongs to, and is required for one: the git
    directory is read from the root's side (:func:`linked_git_dir`). A tree that can't be
    placed, or a missing one, returns a failed call rather than raising, since the operator
    can move a project directory at any time and callers handle "git said no".
    """
    # Off the event loop: placing a linked worktree scans the root's admin directories.
    location = await asyncio.to_thread(_location, tree, root)
    if location is None:
        return 1, "", f"{tree} is not a worktree this project registered"
    initialising = _subcommand(args) == "init"
    refusal = await asyncio.to_thread(
        partial(_untrusted_config, initialising=initialising), tree, root, location
    )
    if refusal is not None:
        return 1, "", refusal
    env = git_config_pins(os.environ)
    if root is not None and tree.resolve() != root.resolve():
        # A worktree's admin directory is writable from the VM, so its `commondir` file
        # could point git at a config the agent wrote; the root's own git dir is pinned.
        common = await asyncio.to_thread(common_dir, root)
        if common is not None:
            env["GIT_COMMON_DIR"] = str(common)
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *GIT_ARG_PINS,
            *location,
            *_with_diff_pins(args),
            cwd=str(tree),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (OSError, NotADirectoryError) as exc:
        return 1, "", f"{tree} is not reachable: {exc}"
    out, err = await proc.communicate()
    if initialising and proc.returncode == 0 and OWN_GITS.recorded(tree) is not None:
        # The operator's own `git init`: the repository it made is theirs.
        _ = await asyncio.to_thread(OWN_GITS.record, tree)
    return (
        proc.returncode or 0,
        out.decode("utf-8", "replace"),
        err.decode("utf-8", "replace"),
    )


async def run_git_ok(tree: Path, *args: str, root: Path | None = None) -> str:
    code, out, err = await run_git(tree, *args, root=root)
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
    # Tracked files first, cache or not, so a branch that already tracks one ends clean.
    # No pathspec: `-- .` fails in a tree that tracks nothing yet.
    _ = await run_git_ok(path, "add", "-u", root=root)
    _ = await run_git_ok(path, "add", "-A", "--", ".", *_NEVER_STAGED, root=root)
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
