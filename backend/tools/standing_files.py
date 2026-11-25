"""Files whose text reaches every later request as standing instructions.

A project's `CLAUDE.md`/`AGENTS.md` (and the file in its root either links to), its
skills' `SKILL.md` and the pinned memories are read into the instructions, so the agent
could rewrite its own orders. A file-tool write to one asks the operator, and no grant
covers it. Everything else that can change one (a command, a background job, git, a merge,
a link) is caught by looking at the files around every tool call: each version an agent
may have written (``services/vm/guest_writes.py``) without an approved write is recorded
(``services/standing_changes.py``), and the readers set it aside as data whenever the file
holds it, until an approved write or the operator's own edit replaces it.
"""

from __future__ import annotations

import asyncio
import os
import stat
from collections.abc import AsyncGenerator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Literal, cast, override

from pydantic_ai import RunContext, ToolReturn, ToolsetTool, WrapperToolset

from prompts.agent import STANDING_CHANGED
from services.home.paths import MEMORY, PROJECT_SKILL_DIRS, SKILLS, Place
from services.home.table import RunHome
from services.home.within import link_text, parts_of, read_within, stat_within
from services.memory_files import INDEX, SUFFIX, parse
from services.projects.worktree import WorktreeBusyError
from services.standing_changes import Signature, StandingChanges, digest
from services.vm.guest_writes import GuestWrites

from .deps import RunDeps
from .home import resolve_run_home
from .repo_instructions import INSTRUCTION_FILENAMES

type StandingKind = Literal["instructions", "skill", "memory"]

#: Why a write to each kind asks, shown on the approval card.
_REASONS: dict[StandingKind, str] = {
    "instructions": "it changes project instructions that later requests follow",
    "skill": "it changes a project skill, which later requests offer as instructions",
    "memory": "it changes a pinned memory, which every later conversation starts from",
}

_SKILL_FILE = "SKILL.md"
_NAMES = frozenset(name.casefold() for name in INSTRUCTION_FILENAMES)

#: Tools whose writes happen inside the machine, where its own watch reports them.
_MACHINE_TOOLS = "shell_"


def own_place(home: RunHome, project_id: str | None) -> Place | None:
    """The thread's own project place: its worktree, else its checkout."""
    default = home.default
    mount = home.mount(default)
    if project_id is None or mount is None or mount.project_id != project_id:
        return None
    return default if default.kind in ("projects", "worktrees") else None


def _project_roots(home: RunHome) -> list[Path]:
    """Every project checkout and worktree in the home: a thread outside a project can
    still write one it leases, and that project's threads read what it leaves."""
    return [m.root for m in home.mounts if m.place.kind in ("projects", "worktrees")]


def _memory_root(home: RunHome) -> Path | None:
    mount = home.mount(MEMORY)
    return mount.root if mount is not None else None


def instruction_targets(root: Path) -> dict[Path, tuple[Path, ...]]:
    """Each instruction file the root offers, by the path it is read from, with every path
    that leads to it: its own name, and a link in the root that points at it."""
    targets: dict[Path, tuple[Path, ...]] = {}
    for name in INSTRUCTION_FILENAMES:
        rel = name
        try:
            if stat.S_ISLNK(stat_within(root, name).st_mode):
                rel = link_text(root, name)
        except OSError:
            continue
        if parts_of(rel) is None or "/" in rel:
            continue
        target = root / rel
        targets[target] = (*targets.get(target, ()), root / name)
    return targets


def standing_kind(home: RunHome, host: Path) -> StandingKind | None:
    """Which kind of standing file ``host`` is, by name alone, compared as the case-blind
    disk compares them."""
    for root in _project_roots(home):
        if host.parent == root and (
            host.name.casefold() in _NAMES or host in instruction_targets(root)
        ):
            return "instructions"
        if host.name.casefold() == _SKILL_FILE.casefold() and any(
            _within(host.parent.parent, root / folder) for folder in PROJECT_SKILL_DIRS
        ):
            return "skill"
    memory = _memory_root(home)
    name = host.name.casefold()
    if memory is not None and host.parent == memory and _is_memory_name(name):
        return "memory"
    return None


def _is_memory_name(name: str) -> bool:
    folded = name.casefold()
    return folded.endswith(SUFFIX) and folded != INDEX.casefold()


def _within(path: Path, folder: Path) -> bool:
    return str(path).casefold() == str(folder).casefold()


def _text_of(root: Path, rel: str) -> str | None:
    found = read_within(root, rel)
    return found[0].decode("utf-8", errors="replace") if found is not None else None


def _edited(text: str, tool_args: Mapping[str, object]) -> str:
    """``text`` with the call's replacements applied, as the harness applies them."""
    pairs: list[tuple[object, object]] = [(tool_args.get("old_text"), tool_args.get("new_text"))]
    replacements = tool_args.get("replacements")
    if isinstance(replacements, list):
        pairs.extend(_pair(item) for item in cast(list[object], replacements))
    for old, new in pairs:
        if isinstance(old, str) and isinstance(new, str) and old:
            text = text.replace(old, new, 1)
    return text


def _pair(item: object) -> tuple[object, object]:
    if isinstance(item, Mapping):
        fields = cast(Mapping[str, object], item)
        return fields.get("old_text"), fields.get("new_text")
    return cast(object, getattr(item, "old_text", None)), cast(
        object, getattr(item, "new_text", None)
    )


def _pinned_either_side(root: Path, rel: str, name: str, tool_args: Mapping[str, object]) -> bool:
    current = _text_of(root, rel)
    if current is not None and parse(current)[2]:
        return True
    if name == "write_file":
        after = tool_args.get("content")
    else:
        after = _edited(current, tool_args) if current is not None else None
    return isinstance(after, str) and parse(after)[2]


async def write_reason(
    home: RunHome, root: Path, rel: str, name: str, tool_args: Mapping[str, object]
) -> str | None:
    """Why this file-tool write changes standing instructions, or None when it doesn't."""
    kind = standing_kind(home, root / rel)
    if kind is None:
        return None
    if kind == "memory" and not await asyncio.to_thread(
        _pinned_either_side, root, rel, name, tool_args
    ):
        return None
    return _REASONS[kind]


async def left_unapproved(deps: RunDeps, host: Path) -> bool:
    """Whether ``host`` holds what the agent left there without an approval."""
    changes = deps.caps.get_optional(StandingChanges)
    if changes is None:
        return False
    recorded = await changes.left_unapproved([host])
    found = await asyncio.to_thread(_read, host)
    return found is not None and digest(found) in recorded.get(host, ())


async def note_approved_write(deps: RunDeps, host: Path, *, kept_unapproved: bool) -> None:
    """An approved file-tool write changed ``host``. An edit of a version the agent left
    unapproved keeps the rest of that version, which the approval did not cover."""
    changes = deps.caps.get_optional(StandingChanges)
    data = await asyncio.to_thread(_read, host)
    if changes is None or data is None:
        return
    if kept_unapproved:
        await changes.mark(host, data)
    else:
        await changes.approve(host, data)


def _read(host: Path) -> bytes | None:
    try:
        return host.read_bytes() if not host.is_symlink() else _followed(host)
    except OSError:
        return None


def _followed(host: Path) -> bytes | None:
    """The bytes a link in its own folder leads to; a link out of it is never read."""
    target = os.readlink(host)
    if parts_of(target) is None or "/" in target:
        return None
    found = read_within(host.parent, target)
    return found[0] if found is not None else None


@dataclass(frozen=True, slots=True)
class _Watched:
    """The standing files a run can reach, by host path, with their home paths."""

    paths: dict[Path, str]
    memory: frozenset[Path]


def _watched(home: RunHome) -> _Watched:
    paths: dict[Path, str] = {}
    for mount in home.mounts:
        if not mount.writable or mount.place.kind not in ("projects", "worktrees"):
            continue
        root = mount.root
        for name in INSTRUCTION_FILENAMES:
            paths[root / name] = f"{mount.place.path}/{name}"
        for target in instruction_targets(root):
            paths[target] = f"{mount.place.path}/{target.name}"
        for folder in PROJECT_SKILL_DIRS:
            for skill in _skill_names(root / folder):
                rel = f"{folder}/{skill}/{_SKILL_FILE}"
                paths[root / rel] = f"{mount.place.path}/{rel}"
    memory = _memory_root(home)
    mount = home.mount(MEMORY)
    memory_files: set[Path] = set()
    if memory is not None and mount is not None and mount.writable:
        for name in _memory_names(memory):
            paths[memory / name] = f"{MEMORY.path}/{name}"
            memory_files.add(memory / name)
    return _Watched(paths, frozenset(memory_files))


def _signature(host: Path) -> Signature:
    try:
        info = os.stat(host)
    except OSError:
        return None
    # ctime too: a command can put mtime back with utime, but not ctime.
    return (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _look(home: RunHome) -> tuple[_Watched, dict[Path, Signature]]:
    watched = _watched(home)
    return watched, {path: _signature(path) for path in watched.paths}


async def watch_standing(deps: RunDeps) -> list[str]:
    """Record every standing file the agent may have changed since the workspace was last
    looked at, without an approved write; returns the home paths of those that now carry
    instructions set aside.

    A change is an agent's when a machine reports writing it, or when a tool that writes
    from the host ran on its folder since the last look (``StandingChanges.look``); any
    other change is the operator's."""
    changes = deps.caps.get_optional(StandingChanges)
    if changes is None:
        return []
    try:
        home = await resolve_run_home(deps)
    except WorktreeBusyError:
        return []
    if home is None:
        return []
    watched, changed = await changes.look(deps.workspace_key, partial(_look, home))
    noted: list[str] = []
    for host in changed:
        data = await asyncio.to_thread(_read, host)
        if data is None:
            continue
        if changes.approved(host, data):
            continue
        await changes.mark(host, data)
        pinned = parse(data.decode("utf-8", errors="replace"))[2]
        if host not in watched.memory or pinned:
            noted.append(watched.paths.get(host, str(host)))
    return sorted(noted)


@dataclass
class StandingWatch(WrapperToolset[RunDeps]):
    """Looks at the standing files around every call, and tells the model when one now
    holds a version that later requests will read as data."""

    @override
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, object],
        ctx: RunContext[RunDeps],
        tool: ToolsetTool[RunDeps],
    ) -> object:
        # What changed since the last call is attributed before this one can add to it.
        before = await watch_standing(ctx.deps)
        async with _host_call(ctx.deps, name):
            result = cast(object, await self.wrapped.call_tool(name, tool_args, ctx, tool))
        noted = sorted({*before, *await watch_standing(ctx.deps)})
        if not noted:
            return result
        return _with_note(result, STANDING_CHANGED.format(files=", ".join(noted)))


@asynccontextmanager
async def _host_call(deps: RunDeps, name: str) -> AsyncGenerator[None]:
    """Marks the folders the tool ``name`` can write from the host for as long as it runs,
    so every reader of them, in this thread or another, can tell its writes from the
    operator's (``GuestWrites.host_call``)."""
    writes = deps.caps.get_optional(GuestWrites)
    if writes is None or name.startswith(_MACHINE_TOOLS):
        yield
        return
    try:
        home = await resolve_run_home(deps)
    except WorktreeBusyError:
        home = None
    roots = [m.root for m in home.mounts if m.writable] if home is not None else []
    async with writes.host_call(roots):
        yield


def _with_note(result: object, note: str) -> object:
    """``result`` with ``note`` after its text, when it has text to add it to."""
    if isinstance(result, str):
        return f"{result}\n\n{note}"
    if isinstance(result, ToolReturn):
        returned = cast(ToolReturn[object], result)
        if isinstance(returned.return_value, str):
            return replace(returned, return_value=f"{returned.return_value}\n\n{note}")
        return returned
    return result


async def left_by_agent(deps: RunDeps, hosts: Iterable[Path]) -> dict[Path, frozenset[str]]:
    """Every digest the agent left unapproved at each of ``hosts`` that has one."""
    changes = deps.caps.get_optional(StandingChanges)
    return await changes.left_unapproved(hosts) if changes is not None else {}


def set_aside(
    recorded: Mapping[Path, frozenset[str]], paths: Iterable[Path], data: bytes
) -> bool:
    """Whether ``data``, read through any of ``paths``, is a version the agent left
    unapproved."""
    found = digest(data)
    return any(found in recorded.get(path, ()) for path in paths)


async def set_aside_skills(deps: RunDeps, home: RunHome) -> list[str]:
    """The thread's own project skills whose `SKILL.md` the agent left unapproved, by name;
    one a published skill of the same name shadows anyway is left alone."""
    own = own_place(home, deps.project_id)
    mount = home.mount(own) if own is not None and own.kind == "projects" else None
    if mount is None:
        return []
    files = await asyncio.to_thread(_skill_files, mount.root)
    recorded = await left_by_agent(deps, files)
    if not recorded:
        return []
    library = home.mount(SKILLS)
    published = await asyncio.to_thread(_skill_names, library.root) if library else set[str]()
    return sorted(
        {
            path.parent.name
            for path, data in files.items()
            if set_aside(recorded, [path], data) and path.parent.name not in published
        }
    )


def _skill_files(root: Path) -> dict[Path, bytes]:
    found: dict[Path, bytes] = {}
    for folder in PROJECT_SKILL_DIRS:
        for name in _skill_names(root / folder):
            read = read_within(root, f"{folder}/{name}/{_SKILL_FILE}")
            if read is not None:
                found[root / folder / name / _SKILL_FILE] = read[0]
    return found


def _skill_names(library: Path) -> set[str]:
    try:
        entries = list(os.scandir(library))
    except OSError:
        return set()
    return {entry.name for entry in entries if entry.is_dir(follow_symlinks=False)}


def _memory_names(root: Path) -> list[str]:
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    return [entry.name for entry in entries if _is_memory_name(entry.name)]
