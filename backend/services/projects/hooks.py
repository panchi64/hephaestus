"""Writing a git hook into a checkout's own repository, which the VM can't.

A checkout's `hooks/` is bound read-only into the VM, because the operator's git runs what
is there. Writing one is the operator's call, made on the approval card that shows the
script (``tools/projects.py:set_hook``); this only writes it.
"""

from __future__ import annotations

import os
from pathlib import Path

#: The hooks git runs (`githooks(5)`); any other name in `hooks/` is never run.
HOOK_NAMES = frozenset(
    {
        "applypatch-msg",
        "pre-applypatch",
        "post-applypatch",
        "pre-commit",
        "pre-merge-commit",
        "prepare-commit-msg",
        "commit-msg",
        "post-commit",
        "pre-rebase",
        "post-checkout",
        "post-merge",
        "pre-push",
        "post-rewrite",
        "reference-transaction",
        "pre-auto-gc",
        "post-index-change",
    }
)


class HookError(Exception):
    """The hook can't be written, and why."""


def write_hook(git_dir: Path, name: str, script: str) -> Path:
    """Write ``script`` as hook ``name`` under ``git_dir/hooks``, executable, replacing any
    hook already there. Returns where it went."""
    if name not in HOOK_NAMES:
        raise HookError(f"{name!r} is not a hook git runs on a working checkout")
    if not script.startswith("#!"):
        raise HookError("the script must start with a `#!` line naming its interpreter")
    hooks = git_dir / "hooks"
    if not git_dir.is_dir() or hooks.is_symlink():
        raise HookError(f"{git_dir} is not a repository whose hooks can be written")
    hooks.mkdir(exist_ok=True)
    target = hooks / name
    if target.is_symlink():
        target.unlink()
    staging = hooks / f".{name}.writing"
    _ = staging.write_text(script, encoding="utf-8")
    os.chmod(staging, 0o755)
    _ = staging.replace(target)
    return target
