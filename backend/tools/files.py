"""Filesystem tools over the agent's home.

``pydantic_ai_harness.FileSystem`` supplies the five tools, with their binary detection,
hash-checked edits and ``ModelRetry`` errors. They act on the run's home on the host
(``tools/home_workspace.py``), whose backend (``services/home/backend.py``) is the
containment boundary. The two searches run `rg` in the conversation's machine, which
mounts the same folders at the same paths, and walk the host folders when there is no
machine. Paths are read from the home, so a result's path can be passed back as written; a
path naming no folder of the home lands in the thread's own place, its project or else its
session folder.

A write over an existing file needs the agent to have read the version there now
(``services/home/reads.py``), and is guarded with that version's hash, so an edit the
operator made meanwhile is never overwritten unseen. A write into a project the thread may
only read, or one its home does not mount, asks the operator first, and an approval leases
that project to the thread, so the next write there does not ask again. A write to the
operator's own folder of a project is recorded so they can put the file back
(``services/home/changes.py``), and the first result in a project carries its instruction
files (``tools/briefing.py``).
"""

from __future__ import annotations

import asyncio
import posixpath
import re
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast, override

from pydantic_ai import (
    AbstractToolset,
    RunContext,
    Tool,
    ToolFailed,
    ToolReturn,
    ToolsetTool,
    WrapperToolset,
)
from pydantic_ai.exceptions import ApprovalRequired, ModelRetry
from pydantic_ai.workspaces import Workspace, WorkspaceUnavailableError
from pydantic_ai_harness import FileSystem
from pydantic_ai_harness.file_system import FileSystemToolset

from core.config import get_settings
from core.diagnostics import render_tool_error
from core.untrusted import wrap_untrusted
from services.approval_grants import NO_GRANT_KEY
from services.conversation_view import FILE_DIFF_KEY
from services.home.backend import Mount
from services.home.command_changes import cap_patch
from services.home.paths import (
    AGENTS,
    DRAFTS,
    GROUPS,
    HOME,
    PLUGINS,
    ROUTINES,
    SESSION,
    SKILLS,
    absolute,
    climbs_out,
)
from services.home.reads import FileReads, content_hash
from services.home.table import RunHome
from services.home.within import read_within
from services.permissions import permission_level
from services.plan_file import PLAN_PATH
from services.projects.worktree import WorktreeBusyError
from services.revisions import unified_patch
from services.sandbox.staging import STAGE_DIR
from services.vm.guest_writes import GuestWrites

from .briefing import with_brief
from .deps import RunDeps
from .describe import registered_tools
from .failures import failed, refused
from .fenced import fenced_result
from .harness_events import attributable
from .home import (
    change_log,
    checkpoint,
    fits,
    lease,
    may_lease,
    reads_key,
    resolve_run_home,
    unmounted_project,
)
from .home_workspace import home_workspace
from .limits import READ_PAGE_CHARS
from .run_home import home_of
from .spill import UNTRUSTED_SUFFIX, is_untrusted_spill, spill_source
from .standing_files import left_unapproved, note_approved_write, write_reason
from .workspace import no_workspace

#: The tools this category offers, by their bare names.
FILE_TOOLS = ("read_file", "write_file", "edit_file", "grep", "list_files")

#: The tools that change a file, by their bare names.
WRITE_TOOLS = frozenset({"write_file", "edit_file"})

#: Written out from the sealed stores, so a write here would be lost at the next publish.
_PUBLISHED = frozenset({SKILLS, AGENTS, PLUGINS, ROUTINES})

#: How the harness's read and info tools report a path that isn't there.
_NOT_FOUND = "Path not found: "

#: The same, namespaced: the conditionally gated names this category contributes.
GATED_TOOLS = frozenset(f"files_{name}" for name in WRITE_TOOLS)

#: Files past this size get no diff in the work log: reading one twice per write is the cost.
_DIFF_SOURCE_BYTES = 512_000

#: A successful text read opens with the harness's `[path | N lines | hash:…]` header; a
#: binary read names its type and size instead, and a failure has no header.
_TEXT_READ = re.compile(r"\A\[[^\n]* \| \d+ lines[ \]]")
#: The content hash on the first line of a read, write or edit result.
_REPORTED_HASH = re.compile(r"hash:([0-9a-f]{12})\]")

#: The tools that walk a folder, and the spellings that name no folder in particular.
_WALKS = frozenset({"list_files", "grep"})
_HERE = frozenset({"", ".", "./"})


def _delegate_read_only(place: str) -> ToolFailed:
    return refused(
        f"{place} is read-only to you",
        hints=[
            "you may write what the agent that spawned you may, and it cannot write here "
            + "either; finish what you can and say in your report what needs writing, so "
            + "it can ask the operator"
        ],
    )


def _worktree_busy(exc: WorktreeBusyError) -> ToolFailed:
    return refused(
        "this project's worktree is in use by another conversation",
        cause=str(exc),
        hints=["carry on with other work and tell the operator it is waiting on that conversation"],
    )


@dataclass
class _HomeFiles(WrapperToolset[RunDeps]):
    """The harness file tools on ``ctx.workspace``, whose file half is the run's home on
    the host (``tools/home_workspace.py``)."""

    @property
    def tools(self) -> Mapping[str, Tool[RunDeps]]:
        """The static registry ``tools/catalog.py`` enumerates for the settings surface."""
        return registered_tools(self.wrapped)

    @override
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, object],
        ctx: RunContext[RunDeps],
        tool: ToolsetTool[RunDeps],
    ) -> object:
        try:
            home = await resolve_run_home(ctx.deps)
        except WorktreeBusyError as exc:
            raise _worktree_busy(exc) from exc
        if home is None:
            raise no_workspace(ctx.deps)
        tool_args = await _in_home_terms(ctx.deps, name, tool_args, home)
        path = tool_args.get("path")
        if (
            name in WRITE_TOOLS
            and permission_level(ctx.deps.permission) == "plan"
            and path != PLAN_PATH
        ):
            raise refused(
                "in plan mode the one file you write is the plan",
                hints=[f"write the plan to {PLAN_PATH}, then call plan_submit"],
            )
        if name in _WALKS and isinstance(path, str) and await _is_missing(home, path):
            # The harness reports a missing folder as "Not a directory", and a search of one as
            # "No matches found", which models read as a folder that exists and is empty.
            raise ModelRetry(
                render_tool_error(
                    f"no such folder: {path}",
                    hints=["it does not exist; list its parent to see what does"],
                )
            )
        if name in _WALKS:
            result = await self._search(name, tool_args, ctx, tool, home)
            if UNTRUSTED_SUFFIX in str(result):
                # A match inside a saved untrusted output carries its text, so the whole
                # result reaches the model fenced, as a read of that file would.
                return wrap_untrusted(str(result), source="saved tool output")
            return result
        standing = await _standing(home, name, tool_args)
        if name in WRITE_TOOLS and isinstance(path, str):
            if await _clear_write(ctx, home, path, also=standing):
                # The lease is on the run's memo, which the workspace reads its home from.
                home = await resolve_run_home(ctx.deps) or home
                standing = standing or await _standing(home, name, tool_args)
        located = home.locate(path) if isinstance(path, str) else None
        if standing is not None and not ctx.tool_call_approved:
            raise ApprovalRequired(
                metadata={NO_GRANT_KEY: f"{standing}, so each change is approved on its own"}
            )
        unapproved_before = (
            await left_unapproved(ctx.deps, located[0].root / located[1])
            if standing is not None and located is not None
            else False
        )
        reads = ctx.deps.caps.get_optional(FileReads)
        where = (located[0].root, located[1]) if located is not None and located[1] else None
        if reads is not None and where is not None and name in WRITE_TOOLS:
            current = await _unseen(reads, reads_key(ctx.deps), *where, str(path))
            if current is not None and tool_args.get("expected_hash") is None:
                # The harness checks it again just before writing, so a change made while
                # this call is in flight is refused too.
                tool_args = {**tool_args, "expected_hash": current}
        log = change_log(ctx.deps) if name in WRITE_TOOLS and located is not None else None
        if log is not None and located is not None:
            await checkpoint(ctx.deps, [located[0]])
            await log.before(located[0], [located[1]])
        # Only a write inside a mount is returned with its diff, so no other is read for one.
        diffed = name in WRITE_TOOLS and located is not None and isinstance(path, str)
        before = await _content(home, path) if diffed and isinstance(path, str) else None
        # After the ledger's snapshot, which records the folders this creates.
        parent = posixpath.dirname(path) if name == "write_file" and isinstance(path, str) else ""
        if parent and not await home.backend.exists(parent):
            # A failure here is left for the write itself to report.
            with suppress(OSError, ValueError):
                await home.backend.make_dir(parent)
        inward = replace(attributable(ctx, f"files_{name}"), workspace=Workspace(home.backend))
        writes = ctx.deps.caps.get_optional(GuestWrites)
        # Taken before the read: a machine's write landing during it counts as after it.
        seq = writes.seq() if writes is not None else 0
        result = cast(object, await super().call_tool(name, tool_args, inward, tool))
        if isinstance(result, str) and result.startswith(_NOT_FOUND):
            # The harness returns a missing path as a successful result. A miss is an
            # answer, so it fails the call without spending a retry.
            raise failed(f"no such file: {path}", hints=["list its folder to see what is there"])
        if reads is not None and where is not None and isinstance(path, str):
            await _record_seen(reads, reads_key(ctx.deps), *where, path, result, seq)
        if log is not None and located is not None:
            await log.after(located[0], [located[1]])
        if standing is not None and located is not None:
            await note_approved_write(
                ctx.deps,
                located[0].root / located[1],
                kept_unapproved=unapproved_before and name == "edit_file",
            )
        diff = (
            _diff(path, before, await _content(home, path))
            if diffed and isinstance(path, str)
            else None
        )
        if diff and located is not None:
            # Metadata rides the stored tool part to the work log and never reaches the model.
            return ToolReturn(
                return_value=await with_brief(ctx, home, [located[0].place], result),
                metadata={FILE_DIFF_KEY: diff},
            )
        if located is None:
            return result
        mount, rel = located
        source = _fence_source(mount, rel) if name == "read_file" else None
        if source is not None:
            # An attached image or PDF reads back as a header and its content: the content
            # passes through as itself, the text around it is fenced.
            return fenced_result(result, source)
        return await with_brief(ctx, home, [mount.place], result)

    async def _search(
        self,
        name: str,
        tool_args: dict[str, object],
        ctx: RunContext[RunDeps],
        tool: ToolsetTool[RunDeps],
        home: RunHome,
    ) -> object:
        """A search with `rg` in the conversation's machine, which respects `.gitignore`;
        without a machine, a walk of the host folders, which has no `file_type` or
        `context` and descends into ignored folders."""
        attributed = attributable(ctx, f"files_{name}")
        try:
            inward = replace(attributed, workspace=Workspace(home_workspace(ctx.deps)))
            return cast(object, await super().call_tool(name, tool_args, inward, tool))
        except WorkspaceUnavailableError:
            pass
        path = tool_args.get("path")
        if name == "grep" and isinstance(path, str):
            tool_args = _glob_from(path, tool_args)
        inward = replace(attributed, workspace=Workspace(home.backend))
        return cast(object, await super().call_tool(name, tool_args, inward, tool))


@dataclass(frozen=True)
class FileRead:
    """A home file read outside a tool call, as ``files_read_file`` would have returned it."""

    path: str
    host: str
    text: str


async def read_again(deps: RunDeps, path: str, *, max_chars: int) -> FileRead | None:
    """``path`` (as a file tool call spelled it) read through the run's home, at most
    ``max_chars`` long, or ``None`` when the home or the file is gone, or the file is an
    image or PDF."""
    home = await home_of(deps)
    if home is None:
        return None
    try:
        path = str((await _in_home_terms(deps, "read_file", {"path": path}, home))["path"])
        located = home.locate(path)
    except ModelRetry:
        return None
    if located is None:
        return None
    reader = FileSystem[RunDeps](
        root_dir=HOME,
        max_read_lines=get_settings().sandbox_files_max_read_lines,
        max_read_chars=max_chars,
    ).get_toolset()
    if not isinstance(reader, FileSystemToolset):
        return None
    result = await reader.read_file(path, workspace=home.backend)
    if not isinstance(result, str) or not _TEXT_READ.match(result):
        return None
    mount, rel = located
    source = _fence_source(mount, rel)
    text = wrap_untrusted(result, source=source) if source is not None else result
    return FileRead(path=path, host=str(mount.root / rel), text=text)


def _fence_source(mount: Mount, rel: str) -> str | None:
    """Where a file a read reaches the model fenced came from, or None for one it reads as
    is: a saved untrusted tool output, or a file someone attached to the conversation."""
    if mount.place != SESSION:
        return None
    if is_untrusted_spill(rel):
        return spill_source(rel)
    if rel.split("/", 1)[0] == STAGE_DIR:
        return f"the attached file {posixpath.basename(rel)}"
    return None


async def _unseen(reads: FileReads, key: str, root: Path, rel: str, path: str) -> str | None:
    """Refused, not retried, so a file the operator keeps changing can't spend the retries."""
    found = await asyncio.to_thread(read_within, root, rel)
    if found is None:  # A new file, or a link, whose containment the home backend checks.
        return None
    data, _ = found
    seen = reads.last(key, root / rel)
    if seen is None:
        raise refused(
            f"{path} has not been read in this conversation",
            hints=["read it with files_read_file, then make the change"],
        )
    current = content_hash(data)
    if seen.stale or seen.hash != current:
        raise refused(
            f"{path} changed since you last read it",
            hints=["the operator or a command changed it; read it again, then edit"],
        )
    return current


async def _record_seen(
    reads: FileReads, key: str, root: Path, rel: str, path: str, result: object, seq: int
) -> None:
    """Record the version a successful read, write or edit left the agent knowing, as of
    the machines' write log number ``seq``."""
    first = result
    if isinstance(result, list):
        parts = cast(list[object], result)
        first = parts[0] if parts else None
    if not isinstance(first, str):
        return
    found = _REPORTED_HASH.search(first.split("\n", 1)[0])
    if found is not None:
        await asyncio.to_thread(reads.saw, key, root, rel, path, found.group(1), seq=seq)


async def _in_home_terms(
    deps: RunDeps, name: str, tool_args: dict[str, object], home: RunHome | None
) -> dict[str, object]:
    """The call's ``path`` as the absolute home path it names.

    Spelled out here because the harness checks a path against ``~`` before the home sees
    it, reading ``~`` as a folder name. A relative path is
    read from the thread's own place, so ``projects/x`` in a project is that project's own
    folder, unless nothing is there and it names a place of the home, mounted or a project
    a write may mount: models drop the ``~/``. A listing or search with no folder named
    walks the thread's own place.
    """
    path = tool_args.get("path")
    if path is not None and not isinstance(path, str):
        return tool_args
    text = (path or "").strip()
    if text.startswith(("~", "/")):
        return {**tool_args, "path": _spelled(text, cwd=HOME)}
    if not text and name not in _WALKS:
        return tool_args
    if home is None:
        return tool_args
    if text in _HERE:
        return {**tool_args, "path": home.default.path}
    own = _spelled(text, cwd=home.default.path)
    head = text.split("/", 1)[0]
    at_home = absolute(text, cwd=HOME)
    if (
        head in GROUPS
        and not _exists(home, f"{home.default.path}/{head}")
        and (
            home.locate(at_home) is not None
            or await unmounted_project(deps, home, at_home) is not None
        )
    ):
        return {**tool_args, "path": at_home}
    return {**tool_args, "path": own}


async def _content(home: RunHome, path: str) -> bytes | None:
    """A file's bytes for the work log's diff; empty for one that doesn't exist yet, None
    for one too large to diff or unreadable."""
    try:
        stat = await home.backend.stat(path)
    except FileNotFoundError:
        return b""
    except OSError, ValueError:
        return None
    if stat.is_dir or (stat.size or 0) > _DIFF_SOURCE_BYTES:
        return None
    try:
        return await home.backend.read_bytes(path)
    except OSError, ValueError:
        return None


def _diff(path: str, before: bytes | None, after: bytes | None) -> str | None:
    """The change a write made, as a unified diff capped for the wire, or None for none."""
    if before is None or after is None or before == after:
        return None
    return cap_patch(unified_patch(path.removeprefix("~/"), before, after) or "")


async def _is_missing(home: RunHome, path: str) -> bool:
    try:
        _ = await home.backend.stat(path)
    except FileNotFoundError:
        return True
    except OSError, ValueError:
        return False
    return False


def _glob_from(path: str, tool_args: dict[str, object]) -> dict[str, object]:
    """``glob`` read from ``path`` for the host walk, which `fnmatch`es it against the path
    from the home root, where `*/name` matches a name at any depth, since `*` spans `/`."""
    glob = tool_args.get("glob")
    if not isinstance(glob, str) or not glob:
        return tool_args
    if "/" not in glob:
        return {**tool_args, "glob": f"*/{glob}"}
    base = posixpath.relpath(path, HOME)
    if base == "." or glob.startswith((f"{base}/", "*")):
        return tool_args
    return {**tool_args, "glob": f"{base}/{glob.removeprefix('./')}"}


def _exists(home: RunHome, path: str) -> bool:
    located = home.locate(path)
    return located is not None and (located[0].root / located[1]).exists()


def _spelled(text: str, *, cwd: str) -> str:
    """``text`` as an absolute home path; one whose ``..`` leaves its place is sent back."""
    climb = climbs_out(text, cwd=cwd)
    if climb is not None:
        hints = [climb.hint] if climb.hint else []
        raise ModelRetry(render_tool_error(str(climb), hints=hints))
    return absolute(text, cwd=cwd)


async def _standing(home: RunHome, name: str, tool_args: Mapping[str, object]) -> str | None:
    """Why this write changes standing instructions (``tools/standing_files.py``), if it does."""
    path = tool_args.get("path")
    located = home.locate(path) if name in WRITE_TOOLS and isinstance(path, str) else None
    if located is None or not located[1]:
        return None
    return await write_reason(home, located[0].root, located[1], name, tool_args)


async def _clear_write(
    ctx: RunContext[RunDeps], home: RunHome, path: str, *, also: str | None = None
) -> bool:
    """Ask before a write into a place the thread may only read; lease it once approved.
    ``also`` is why the write changes standing instructions, for the same card. Returns
    whether a lease was taken."""
    place = home.place_of(path) or await unmounted_project(ctx.deps, home, path)
    if place is None or home.writable(place):
        return False
    mount = home.mount(place)
    if mount is not None and mount.added:
        raise refused(
            f"the operator added {place.path} as read only",
            hints=["only they can change that, from the folder's chip in the composer"],
        )
    if place in _PUBLISHED:
        raise refused(
            f"{place.path} shows what the operator published, and only publishing changes it",
            hints=[
                f"write the changed version under {DRAFTS.path}/{place.kind} and tell the "
                + "operator it waits for them to publish it"
            ],
        )
    if not may_lease(ctx.deps):
        raise _delegate_read_only(place.path)
    if mount is None and not await fits(ctx.deps, home, place):
        raise refused(
            f"the folders the operator added leave no room to mount {place.path}",
            hints=["ask them to remove one from the composer, then write again"],
        )
    if not ctx.tool_call_approved:
        # The lease is the standing approval, for this place alone; a grant on the tool
        # would cover writes to every other place too. One approval answers both asks, so
        # the card says when this write also changes standing instructions.
        metadata: dict[str, object] = {
            NO_GRANT_KEY: f"writing to {place.path} is approved for that place alone"
        }
        if also is not None:
            metadata["explanation"] = f"This write also matters because {also}."
        raise ApprovalRequired(metadata=metadata)
    try:
        _ = await lease(ctx.deps, home, place)
    except WorktreeBusyError as exc:
        # The lease stands, as the operator approved it; the remount waits for the worktree.
        raise _worktree_busy(exc) from exc
    return True


def files_toolset() -> AbstractToolset[RunDeps]:
    """The ``files`` category, built once at app assembly and shared by every run."""
    toolset = FileSystem[RunDeps](
        root_dir=HOME,
        max_read_lines=get_settings().sandbox_files_max_read_lines,
        max_read_chars=READ_PAGE_CHARS,
        tools=FILE_TOOLS,
    ).get_toolset()
    assert toolset is not None
    return _HomeFiles(toolset)
