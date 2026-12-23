"""The `shell` category: commands in the conversation's VM, and widening what it reaches.

``run_command``, ``start_command``, ``check_command`` and ``stop_command`` are the harness
``Shell`` acting on ``ctx.workspace`` (``tools/home_workspace.py``), so they run in the
conversation's machine, which mounts the home's folders at their home paths. A command
runs without asking at every level that may act: the VM bounds it, each turn's file
changes can be put back, and what it sends out passes the egress gate. ``cd`` carries over
between the commands of one turn. What a command changed in the folders it may write rides
its result to the work log as a patch (``services/home/command_changes.py``), and a file it
changed must be read again before a file tool edits it.

``request_egress`` is an exit: reaching a host the allowlist does not name, or sending
data to one, leaves the box. A grant applies to the running VM.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import override

from pydantic_ai import (
    AbstractToolset,
    ModelRetry,
    RunContext,
    ToolDefinition,
    ToolReturn,
    ToolsetTool,
)
from pydantic_ai_harness import LLM_API_KEY_ENV_PATTERNS
from pydantic_ai_harness.shell import ShellToolset

from core.diagnostics import render_tool_error
from core.exceptions import InvalidInputError
from services.conversation_view import FILE_DIFF_KEY
from services.egress import EgressPolicy, normalise_domain
from services.home.backend import Mount
from services.home.checkpoints import Checkpoints
from services.home.command_changes import (
    Baseline,
    CommandBaselines,
    PlacedChange,
    changes_since,
    render,
    snapshot,
)
from services.home.git_watch import NestedRepoGuard
from services.home.paths import SESSION
from services.home.reads import FileReads, content_hash
from services.home.workspace import HomeWorkspace
from services.projects.worktree import WorktreeBusyError
from services.vm.command_watch import CommandWatch
from services.vm.egress import EgressGate, UploadGrants
from services.vm.guest_writes import GuestWrites

from .deps import RunDeps
from .failures import unavailable
from .home import checkpoint, reads_key, resolve_run_home
from .limits import SHELL_MAX_OUTPUT_CHARS, SHELL_TIMEOUT_S
from .shell_output import UNKNOWN_COMMAND, framed_output, with_notes
from .workspace import not_in_vm

#: A background command's log is emptied past this, so one that logs without end cannot
#: fill the disk it shares with the thread's files.
_MAX_LOG_BYTES = 100_000_000

#: Where the shell keeps a run's working directory and background jobs. The harness's own
#: folder name, which the file tools hide and checkpoints skip.
_STATE_FOLDER = ".pydantic-ai-harness/shell"
SHELL_STATE = f"{SESSION.path}/{_STATE_FOLDER}"

#: The harness's last line of a started command, and of a check that saw it end.
_STARTED_ID = re.compile(r"\nID: ([0-9a-f]{32})\Z")
_FINISHED = re.compile(r"\n\[status: finished\](?:\n\[exit code: -?\d+\])?\Z")

#: What a check or a stop says of a command it started whose job folder is gone.
ENDED_WITHOUT_OUTPUT = "This command has ended and its output is gone."

#: The tools that start something new, so a checkpoint is taken first.
_STARTING_TOOLS = frozenset({"run_command", "start_command"})


def in_vm(ctx: RunContext[RunDeps]) -> bool:
    """Whether this run's commands reach the conversation's VM and nothing else."""
    return isinstance(ctx.workspace.backend, HomeWorkspace)


class ShellCategory(ShellToolset[RunDeps]):
    """The harness shell, checkpointing the home before a command and appending what the
    VM's watchers did meanwhile to its result."""

    def __init__(self) -> None:
        super().__init__(
            allowed_commands=[],
            # The VM is the fence; a denylist of command names would only get in the way.
            denied_commands=[],
            denied_operators=[],
            default_timeout=SHELL_TIMEOUT_S,
            max_output_chars=SHELL_MAX_OUTPUT_CHARS,
            persist_cwd=True,
            allow_interactive=False,
            max_log_bytes=_MAX_LOG_BYTES,
            denied_env_patterns=LLM_API_KEY_ENV_PATTERNS,
            id="shell",
        )
        #: Workspaces whose state folder this run already made, saving a VM round trip.
        self._state_made: set[object] = set()
        _ = self.add_function(
            request_egress,
            name="request_egress",
            requires_approval=True,
            prepare=_only_where_there_is_someone_to_ask,
        )

    @override
    async def _jobs_base(self, ctx: RunContext[RunDeps]) -> str:
        # The harness keeps its state under the working directory, which is often the
        # operator's project; this conversation's session folder holds it instead.
        if isinstance(ctx.workspace.backend, HomeWorkspace):
            try:
                home = await resolve_run_home(ctx.deps)
            except WorktreeBusyError:
                home = None
            if home is not None and home.mount(SESSION) is not None:
                if ctx.workspace not in self._state_made:
                    await ctx.workspace.make_dir(SHELL_STATE)
                    self._state_made.add(ctx.workspace)
                return SHELL_STATE
        return await super()._jobs_base(ctx)

    @override
    async def for_run(self, ctx: RunContext[RunDeps]) -> AbstractToolset[RunDeps]:
        # The base class would hand back a plain `ShellToolset` without the checkpoint;
        # each run gets its own working directory either way.
        return ShellCategory()

    @override
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, object],
        ctx: RunContext[RunDeps],
        tool: ToolsetTool[RunDeps],
    ) -> object:
        if name in _STARTING_TOOLS:
            # A command runs unasked because the VM bounds it, so one that would run
            # anywhere else is refused rather than run.
            if not in_vm(ctx):
                raise not_in_vm()
            await _checkpoint_home(ctx.deps)
        key = ctx.deps.workspace_key
        baselines = ctx.deps.caps.get_optional(CommandBaselines)
        starting = baselines if name == "start_command" else None
        if starting is not None:
            starting.starting(key)
        result: object = None
        try:
            watch = await _watch(ctx.deps, name) if in_vm(ctx) else None
            call = partial(super().call_tool, name, tool_args, ctx, tool)
            result = await _watched(ctx, name, tool_args, call)
        finally:
            if starting is not None:
                starting.started(key, _started_id(result))
        ended = str(tool_args.get("command_id")) if _saw_end(name, result) else None
        if isinstance(result, str) and result.startswith(UNKNOWN_COMMAND):
            if baselines is None or ended is None or not baselines.is_unread(key, ended):
                raise ModelRetry(
                    render_tool_error(
                        f"no background command has the ID {tool_args.get('command_id')!r}",
                        hints=["pass the ID `start_command` returned"],
                    )
                )
            # Not a failure, which couldn't carry what the command changed to the work log.
            result = ENDED_WITHOUT_OUTPUT
        elif isinstance(result, str):
            result = framed_output(name, result)
        notes = [*await _quarantine_notes(ctx.deps), *_egress_notes(ctx.deps)]
        if isinstance(result, str):
            result = with_notes(result, notes)
        diff = await _changed(ctx.deps, watch) if watch is not None else None
        if watch is not None and baselines is not None and ended is not None:
            baselines.ended(key, ended)
        if diff is not None:
            # Metadata rides the stored tool part to the work log and never reaches the model.
            return ToolReturn(return_value=result, metadata={FILE_DIFF_KEY: diff})
        return result


async def _only_where_there_is_someone_to_ask(
    ctx: RunContext[RunDeps], tool_def: ToolDefinition
) -> ToolDefinition | None:
    """Withheld from a delegated run, which has nobody to ask and no output type for a
    deferred call; it reports the host it could not reach instead."""
    return None if ctx.deps.delegated_approved else tool_def


async def request_egress(
    ctx: RunContext[RunDeps], domains: list[str], reason: str, uploads: bool = False
) -> dict[str, object]:
    """Asks the operator to let this conversation's computer reach more hosts, or, with
    `uploads`, send data to them (a git push, publishing a package, a form post).

    Use it after a command failed because a host is not reachable or an upload was
    stopped, or before one you know will need it. Package registries and source hosts are
    reachable already, for reading. Name every host the work needs in one call, since each
    call is a separate approval. An approval lasts for the rest of this conversation and
    applies to the running VM at once, so run the same command again.

    Returns `allowed`, every domain the VM may now reach.

    Args:
        domains: The hosts, as domains (`api.example.com`). A domain also covers its
            subdomains. A URL is reduced to its host.
        reason: One line on what the work fetches from or sends to these hosts.
        uploads: Also let the VM send data to these hosts.
    """
    del reason  # The approval card reads it from the call's arguments.
    policy = ctx.deps.caps.get_optional(EgressPolicy)
    if policy is None:
        raise unavailable(
            "egress cannot be widened right now: no allowlist is configured",
            hints=["work with the hosts you can already reach"],
        )
    try:
        allowed = await policy.allow(ctx.deps.scratch_key, domains)
    except InvalidInputError as exc:
        # Approval precedes parsing, so a malformed domain comes back as something to fix.
        raise ModelRetry(
            render_tool_error(
                "a domain was not accepted",
                cause=str(exc),
                hints=["name each host as a domain such as `api.example.com`, then call again"],
            )
        ) from exc
    grants = ctx.deps.caps.get_optional(UploadGrants)
    if uploads and grants is not None:
        grants.grant(ctx.deps.scratch_key, (normalise_domain(d) for d in domains))
    return {"allowed": sorted(allowed), "uploads": uploads}


async def _watched(
    ctx: RunContext[RunDeps],
    name: str,
    tool_args: dict[str, object],
    call: Callable[[], Awaitable[object]],
) -> object:
    """``call``'s result, telling the command watch what it started, saw end or stopped."""
    deps = ctx.deps
    watch = deps.caps.get_optional(CommandWatch)
    if watch is None:
        return await call()
    command_id = str(tool_args.get("command_id"))
    # Held across the call, so an end the agent is about to read isn't also announced.
    held = (
        watch.hold(deps.workspace_key, command_id)
        if name in ("check_command", "stop_command")
        else None
    )
    seen = False
    try:
        result = await call()
        if name == "start_command" and isinstance(result, str):
            await _watch_started(ctx, watch, str(tool_args.get("command")), result)
        seen = _saw_end(name, result)
    finally:
        if held is not None:
            watch.release(held)
    if seen and held is not None:
        # An agent sharing the computer may read or stop another thread's command.
        if held.conversation_id == deps.conversation_id:
            watch.forget(deps.workspace_key, command_id)
        elif name == "stop_command":
            held.stopped = True
    return result


def _started_id(result: object) -> str | None:
    found = _STARTED_ID.search(result) if isinstance(result, str) else None
    return found.group(1) if found is not None else None


def _saw_end(name: str, result: object) -> bool:
    """Whether the call's result shows its command stopped, finished, or gone with its job
    folder, which a stop cut off before it returned leaves behind."""
    if not isinstance(result, str):
        return False
    return name == "stop_command" or (
        name == "check_command"
        and (result.startswith(UNKNOWN_COMMAND) or _FINISHED.search(result) is not None)
    )


async def _watch_started(
    ctx: RunContext[RunDeps], watch: CommandWatch, command: str, result: str
) -> None:
    """Watch the command ``result`` names, when its job folder is in the session folder."""
    deps = ctx.deps
    command_id = _started_id(result)
    if command_id is None or not deps.conversation_id:
        return
    if not isinstance(ctx.workspace.backend, HomeWorkspace):
        return
    try:
        home = await resolve_run_home(deps)
    except WorktreeBusyError:
        return
    session = home.mount(SESSION) if home is not None else None
    if session is None:
        return
    watch.watch(
        owner_id=deps.owner_id,
        conversation_id=deps.conversation_id,
        key=deps.workspace_key,
        root=session.root,
        folder=f"{_STATE_FOLDER}/{command_id}",
        command_id=command_id,
        command=command,
    )


@dataclass(frozen=True, slots=True)
class _Watch:
    store: Checkpoints
    mounts: tuple[Mount, ...]
    #: The snapshot this call's changes are read from; None to only start a baseline.
    before: Baseline | None


async def _watch(deps: RunDeps, name: str) -> _Watch | None:
    """What a command call's changes will be read against: a snapshot taken now for a
    command run to completion, the background baseline for a check or a stop."""
    store = deps.caps.get_optional(Checkpoints)
    baselines = deps.caps.get_optional(CommandBaselines)
    if store is None or baselines is None:
        return None
    try:
        home = await resolve_run_home(deps)
    except WorktreeBusyError:
        return None
    if home is None:
        return None
    mounts = tuple(home.mounts)
    baseline = baselines.get(deps.workspace_key)
    if name == "run_command":
        return _Watch(store, mounts, await _baseline(deps, store, mounts))
    if name == "start_command":
        if baseline is None:
            baselines.set(deps.workspace_key, await _baseline(deps, store, mounts))
        return None
    return _Watch(store, mounts, baseline) if baseline is not None else None


async def _baseline(deps: RunDeps, store: Checkpoints, mounts: tuple[Mount, ...]) -> Baseline:
    writes = deps.caps.get_optional(GuestWrites)
    # The number first: a machine write that lands during the snapshot counts as after it.
    seq = writes.seq() if writes is not None else 0
    return Baseline(await snapshot(store, mounts), seq)


async def _changed(deps: RunDeps, watch: _Watch) -> str | None:
    """The patch of what a process in a machine wrote during the call, leaving out the
    operator's and the file tools' changes (the operator's arrive as
    ``FileReads.outside_changes_notice``). Each file it shows must be read again before an edit."""
    if watch.before is None:
        return None
    writes = deps.caps.get_optional(GuestWrites)
    # Taken before the snapshot: a write landing during it falls in the next window too.
    start = writes.seq() if writes is not None else 0
    changes, after = await changes_since(watch.store, watch.mounts, watch.before.trees)
    baselines = deps.caps.get_optional(CommandBaselines)
    if baselines is not None and baselines.get(deps.workspace_key) is not None:
        # A background command's changes made during this call are shown with it.
        baselines.set(deps.workspace_key, Baseline(after, start))
    reads = deps.caps.get_optional(FileReads)
    key = reads_key(deps)
    by_machine: dict[Path, bool | None] = {}
    if writes is not None and changes:
        # Settled after the snapshot, so every machine write the snapshot saw is in the log.
        settled = await writes.settle(c.host for c in changes)
        by_machine = {
            c.host: writes.wrote(
                c.host, watch.before.seq, settled, inode=c.inode, replaced=c.replaced
            )
            for c in changes
        }

    def a_commands(placed: PlacedChange) -> bool:
        return by_machine.get(placed.host) is not False

    def written_by_a_file_tool(placed: PlacedChange) -> bool:
        seen = reads.last(key, placed.host) if reads is not None else None
        after_bytes = placed.change.after
        return (
            seen is not None and after_bytes is not None and seen.hash == content_hash(after_bytes)
        )

    shown = [c for c in changes if a_commands(c) and not written_by_a_file_tool(c)]
    if reads is not None:
        reads.changed_by_agent(key, (c.host for c in shown))
    return render(shown)


async def _checkpoint_home(deps: RunDeps) -> None:
    """A command can write anywhere the VM mounts, so every checkout is snapshotted first."""
    try:
        home = await resolve_run_home(deps)
    except WorktreeBusyError:
        return
    if home is not None:
        await checkpoint(deps, home.mounts)


def _egress_notes(deps: RunDeps) -> list[str]:
    """What the egress gate stopped the machine sending since the agent last heard."""
    gate = deps.caps.get_optional(EgressGate)
    return [stop.describe() for stop in gate.drain(deps.workspace_key)] if gate else []


async def _quarantine_notes(deps: RunDeps) -> list[str]:
    """What the nested-repository guard moved out since the agent last heard."""
    guard = deps.caps.get_optional(NestedRepoGuard)
    moved = guard.drain(deps.workspace_key) if guard is not None else []
    if not moved:
        return []
    try:
        home = await resolve_run_home(deps)
    except WorktreeBusyError:
        home = None
    places = {m.root.resolve(): m.place.path for m in home.mounts} if home is not None else {}
    return [q.describe(places.get(q.root, str(q.root))) for q in moved]


def shell_toolset() -> AbstractToolset[RunDeps]:
    """The `shell` category, built once at app assembly; each run gets its own copy."""
    return ShellCategory()
