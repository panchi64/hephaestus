"""The `shell` category: commands in the conversation's VM, and widening what it reaches.

``run_command``, ``start_command``, ``check_command`` and ``stop_command`` are the harness
``Shell`` acting on ``ctx.workspace`` (``tools/home_workspace.py``), so they run in the
conversation's machine, which mounts the home's folders at their home paths. A command
runs without asking at every level that may act: the VM bounds it, each turn's file
changes can be put back, and what it sends out passes the egress gate. ``cd`` carries over
between the commands of one turn.

``request_egress`` is an exit: reaching a host the allowlist does not name, or sending
data to one, leaves the box. A grant applies to the running VM.
"""

from __future__ import annotations

from typing import cast, override

from pydantic_ai import AbstractToolset, RunContext, ToolDefinition, ToolsetTool
from pydantic_ai_harness import LLM_API_KEY_ENV_PATTERNS
from pydantic_ai_harness.shell import ShellToolset

from core.exceptions import InvalidInputError
from services.egress import EgressPolicy, normalise_domain
from services.home.git_watch import NestedRepoGuard
from services.home.workspace import HomeWorkspace
from services.projects.worktree import WorktreeBusyError
from services.vm.egress import EgressGate, UploadGrants

from .deps import RunDeps
from .home import checkpoint, resolve_run_home
from .limits import SHELL_MAX_OUTPUT_CHARS, SHELL_TIMEOUT_S

#: A background command's log is emptied past this, so one that logs without end cannot
#: fill the disk it shares with the thread's files.
_MAX_LOG_BYTES = 100_000_000

#: The tools that start something new, so a checkpoint is taken first.
_STARTING_TOOLS = frozenset({"run_command", "start_command"})

NOT_IN_VM = (
    "This command was not run: your computer is unavailable right now, and commands run "
    "nowhere else."
)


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
        _ = self.add_function(
            request_egress,
            name="request_egress",
            requires_approval=True,
            prepare=_only_where_there_is_someone_to_ask,
        )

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
                return NOT_IN_VM
            await _checkpoint_home(ctx.deps)
        result = cast(object, await super().call_tool(name, tool_args, ctx, tool))
        notes = [*await _quarantine_notes(ctx.deps), *_egress_notes(ctx.deps)]
        if notes and isinstance(result, str):
            return "\n\n".join((result, *notes))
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
        return {
            "ok": False,
            "error": "Egress cannot be widened right now: no allowlist is "
            + "configured. Work with the hosts you can already reach.",
        }
    try:
        allowed = await policy.allow(ctx.deps.scratch_key, domains)
    except InvalidInputError as exc:
        # Approval precedes parsing, so a malformed domain comes back as something to fix.
        return {"ok": False, "error": str(exc)}
    grants = ctx.deps.caps.get_optional(UploadGrants)
    if uploads and grants is not None:
        grants.grant(ctx.deps.scratch_key, (normalise_domain(d) for d in domains))
    return {"allowed": sorted(allowed), "uploads": uploads}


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
