"""The listing of the thread's session folder, which `agent/state.py` states each turn.

It is read from disk, so it stays right after a fold has summarised the calls that wrote
the files. It creates nothing: see `settled_workspace`.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from services.home.paths import SESSION
from services.home.scratch import ScratchDirs
from services.sandbox.walk import excluded, walk_files
from services.workspace import scratch_key

from .deps import PromptContextRequest

# A model told a partial listing is whole writes a missing file again, so the second form
# is used whenever anything was capped or pruned.
_PREAMBLE_WHOLE = (
    "Files already in your session folder, read from disk. This is the whole of it "
    "— work you did earlier in this conversation is here, including work from before "
    "anything you can still see in the history above. Read a file before assuming what "
    "is in it, and do not rebuild something that is already listed."
)
_PREAMBLE_PARTIAL = (
    "Files already in your session folder, read from disk. This is a sample, not "
    "the whole of it — work you did earlier in this conversation is here, including "
    "work from before anything you can still see in the history above. List a "
    "directory before concluding a file is missing, and do not rebuild something that "
    "is already listed."
)

# The most entries the listing names before it counts the rest, to bound its tokens.
MAX_ENTRIES = 200

# The most entries the walk visits, to bound the syscalls over a folder the agent sizes.
_MAX_SCAN = 5_000

# Pruned from the walk but named, so the agent doesn't reinstall, rebuild or re-clone them.
_WORTH_NAMING = (".venv", ".venv-vm", "venv", "node_modules", ".git", "dist", "build")


def _human(size: int) -> str:
    """A file's size: bytes up to a kilobyte, then one decimal."""
    if size < 1024:
        return f"{size}B"
    for unit, scale in (("K", 1024), ("M", 1024**2), ("G", 1024**3)):
        if size < scale * 1024 or unit == "G":
            return f"{size / scale:.1f}{unit}"
    return f"{size}B"  # unreachable; the loop returns at G


def _listing(root: Path, excludes: tuple[str, ...]) -> tuple[str, bool]:
    """The newest files as path-sorted ``path  size`` lines, and whether any were left out."""
    entries: list[tuple[float, str, int]] = []
    scan_capped = False
    for rel, full in walk_files(root, excludes):
        if len(entries) >= _MAX_SCAN:
            scan_capped = True
            break
        try:
            stat = full.stat()
        except OSError:  # vanished mid-walk — the agent's own process may be writing
            continue
        entries.append((stat.st_mtime, rel, stat.st_size))
    if not entries:
        return "", scan_capped

    total = len(entries)
    entries.sort(key=lambda e: e[0], reverse=True)
    kept = entries[:MAX_ENTRIES]
    lines = [
        f"{SESSION.path}/{rel}  {_human(size)}"
        for _mtime, rel, size in sorted(kept, key=lambda e: e[1])
    ]
    if total > len(kept) or scan_capped:
        elided = sorted(
            {rel.split("/", 1)[0] for _m, rel, _s in entries[MAX_ENTRIES:] if "/" in rel}
        )
        where = f" (mostly under {', '.join(elided[:6])})" if elided else ""
        # "at least", because past the scan cap the count is a floor rather than a total.
        count = f"at least {total - len(kept)}" if scan_capped else str(total - len(kept))
        lines.append(f"… and {count} more{where} — list a directory to see them.")
    return "\n".join(lines), total > len(kept) or scan_capped


def _also_present(root: Path, excludes: tuple[str, ...]) -> str:
    """The `_WORTH_NAMING` directories present and excluded by the operator's setting."""
    found = [name for name in _WORTH_NAMING if excluded(name, excludes) and (root / name).is_dir()]
    if not found:
        return ""
    return (
        f"Also present, not listed: {', '.join(f'{n}/' for n in found)}. "
        "You already have these — don't reinstall, rebuild or re-clone them."
    )


async def workspace_context(req: PromptContextRequest) -> str:
    """This conversation's session files; ``""`` without any or without a sandbox.

    A project is never listed: it is the operator's repository, with git to say what is in it.
    """
    scratch = req.caps.get_optional(ScratchDirs)
    if scratch is None:
        return ""
    root = scratch.settled_workspace(scratch_key(req.workspace_key))
    if root is None:
        return ""
    # Off the loop: the agent decides how large the directory is.
    return await asyncio.to_thread(_render, root, scratch.walk_excludes)


def _render(root: Path, excludes: tuple[str, ...]) -> str:
    """The block, or ``""``. Blocking IO — call it off the event loop."""
    listing, partial = _listing(root, excludes)
    also = _also_present(root, excludes)
    if not listing and not also:
        return ""
    # Anything pruned makes the listing a sample, whatever the caps did: the directories
    # named below are real files the block does not show.
    preamble = _PREAMBLE_WHOLE if not (partial or also) else _PREAMBLE_PARTIAL
    body = "\n\n".join(part for part in (listing, also) if part)
    return f"{preamble}\n\n{body}"
