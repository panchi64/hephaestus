"""The run's workspace, as Pydantic AI hands it to every tool as ``ctx.workspace``.

Files act on the run's home on the host; commands run in the conversation's machine,
which mounts the same folders (``services/home/workspace.py``). Workspace refs in the
message history are ignored: the machine is keyed by the conversation, not by a ref.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import override

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.workspaces import WorkspaceBackend, WorkspaceRef, WorkspaceUnavailableError

from services.egress import EgressPolicy
from services.home.table import RunHome
from services.home.workspace import HomeWorkspace, machine_spec
from services.offline import OfflineModeService
from services.permissions import AutoEnv, environment_clears
from services.projects.worktree import WorktreeBusyError
from services.vm.egress import EgressRules
from services.vm.machines import ConversationMachines, MachineSpec

from .deps import RunDeps
from .home import resolve_run_home
from .workspace import unavailable


async def allowed_hosts(deps: RunDeps) -> tuple[str, ...] | None:
    """The hosts this run's commands may reach, or None for no network: offline mode, or
    nothing allowed. smol's allowlist takes a name and its subdomains, so ``*.x`` is ``x``."""
    offline = deps.caps.get_optional(OfflineModeService)
    if offline is not None and offline.state().effective_offline:
        return None
    policy = deps.caps.get_optional(EgressPolicy)
    if policy is None:
        return None
    domains = await policy.allowed_for(deps.scratch_key)
    hosts = sorted({domain.removeprefix("*.") for domain in domains})
    return tuple(hosts) or None


async def egress_rules(deps: RunDeps) -> EgressRules | None:
    """What this run's machine may send out, or None for no network. At Full an upload
    passes unasked; below it, the egress gate stops one the operator hasn't granted."""
    hosts = await allowed_hosts(deps)
    if hosts is None:
        return None
    return EgressRules(
        scratch_key=deps.scratch_key, allow_hosts=hosts, uploads_free=deps.permission == "yolo"
    )


async def run_machine(deps: RunDeps) -> tuple[MachineSpec, EgressRules | None]:
    """What this run's machine mounts and reaches, and its egress rules."""
    rules = await egress_rules(deps)
    spec = machine_spec(await required_home(deps), rules.allow_hosts if rules else None)
    return spec, rules


async def auto_env(deps: RunDeps) -> AutoEnv:
    """The VM facts Auto's rule reads for this run, now."""
    machines = deps.caps.get_optional(ConversationMachines)
    try:
        home = await resolve_run_home(deps)
    except WorktreeBusyError:
        home = None
    return AutoEnv(
        vm_up=machines is not None and machines.platform.available, home_known=home is not None
    )


#: What the model is told when a call Auto cleared meets a VM that has changed since.
ENV_CHANGED = (
    "This command was not run: the conversation's VM became unavailable or its workspace "
    "busy after Auto cleared it. Run it again to have it ruled on afresh."
)


async def env_still_clears(deps: RunDeps, tool: str) -> bool:
    """Whether the VM still bounds a call Auto cleared for running in it."""
    cleared, _ = environment_clears(tool, await auto_env(deps))
    return cleared


async def still_bounded(ctx: RunContext[RunDeps], tool: str) -> bool:
    """False for a call Auto cleared for the VM when the VM has changed since."""
    call_id = ctx.tool_call_id
    if call_id is None or call_id not in ctx.deps.env_cleared:
        return True
    ctx.deps.env_cleared.discard(call_id)
    return await env_still_clears(ctx.deps, tool)


async def required_home(deps: RunDeps) -> RunHome:
    """The run's home, or raise ``WorkspaceUnavailableError`` saying why there is none."""
    try:
        resolved = await resolve_run_home(deps)
    except WorktreeBusyError as exc:
        raise WorkspaceUnavailableError(str(exc)) from exc
    if resolved is None:
        raise WorkspaceUnavailableError(unavailable(deps))
    return resolved


def home_workspace(deps: RunDeps) -> HomeWorkspace:
    async def home() -> RunHome:
        return await required_home(deps)

    async def egress() -> EgressRules | None:
        return await egress_rules(deps)

    return HomeWorkspace(
        deps.workspace_key, home, egress, deps.caps.get_optional(ConversationMachines)
    )


@dataclass
class HomeWorkspaceCapability(AbstractCapability[RunDeps]):
    @override
    def get_workspace(
        self, ctx: RunContext[RunDeps], *, ref: WorkspaceRef | None
    ) -> WorkspaceBackend | None:
        return home_workspace(ctx.deps)
