"""Committing in the operator's own checkout, for the agent, by the backend's git.

The VM binds the checkout's `.git` read-only, because a guest that could write it could
set `core.fsmonitor` or a hook for the operator's git and editor to run, and smol mounts
only folders, so `index` and `HEAD` can't be bound writable on their own. The commit runs
here instead, as the operator's git identity, with the hook, fsmonitor, pager and signing
pins (``run_git``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .repo import WorktreeError, run_git, run_git_ok


@dataclass(frozen=True, slots=True)
class Committed:
    sha: str
    branch: str
    #: `git show --stat` of the commit, for the agent to report.
    stat: str


async def commit_checkout(
    root: Path, message: str, *, paths: Sequence[str] | None = None, branch: str | None = None
) -> Committed | None:
    """Stage ``paths`` (relative to ``root``), or every change, and commit them with
    ``message``, first switching to ``branch`` and creating it from HEAD when it doesn't
    exist. None when nothing was staged.

    Raises:
        WorktreeError: git refused, with its own message.
    """
    if not message.strip():
        raise WorktreeError("a commit needs a message")
    if branch:
        await _switch(root, branch)
    if paths:
        _ = await run_git_ok(root, "add", "-A", "--", *(f":(literal){p}" for p in paths))
    else:
        _ = await run_git_ok(root, "add", "-A")
    staged, _, _ = await run_git(root, "diff", "--cached", "--quiet")
    if staged == 0:
        return None
    _ = await run_git_ok(root, "commit", "-q", "-m", message)
    sha = (await run_git_ok(root, "rev-parse", "HEAD")).strip()
    current = (await run_git_ok(root, "rev-parse", "--abbrev-ref", "HEAD")).strip()
    stat = await run_git_ok(root, "show", "--stat", "--format=%h %s", "HEAD")
    return Committed(sha=sha, branch=current, stat=stat.strip())


async def _switch(root: Path, branch: str) -> None:
    code, _, err = await run_git(root, "check-ref-format", "--branch", branch)
    if code != 0:
        raise WorktreeError(err.strip() or f"{branch!r} is not a valid branch name")
    exists, _, _ = await run_git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
    if exists == 0:
        _ = await run_git_ok(root, "switch", branch)
    else:
        _ = await run_git_ok(root, "switch", "-c", branch)
