"""Spawning agents and reaching them afterwards: the implementation.

The abstraction lives in ``services/subagents/``, where ``tools/`` can name it; this half
composes real chat turns. Private (the underscore keeps manifest discovery from taking it
for a feature).

Spawning is: make a conversation, decide its reach and files, and submit the turn a route
would. Messages, reports and stops ride existing runs or wakes (``_subagent_wake.py``).

Every spawned agent belongs to the delegation tree of the spawning thread, rooted at the
operator's thread. A handle is unique within a tree, which bounds who may address whom: an
agent can message, read or list anything in its tree and stop only what is below it.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import override
from uuid import uuid4

from agent import awaiting_kind
from agent.recompose import ParkedFacts, Recomposed, register_recompose
from core.exceptions import InvalidInputError, NotFoundError
from harness.manifest import HarnessContext
from harness.turns import UnattendedTurns
from models.subagent import SubagentRecord
from prompts.voice import CLASSES
from routes.chat import TurnModels, resolve_choice
from routes.chat.thread_composer import ThreadComposer
from runs import RunRegistry, RunStatus
from runs.stop import StopCause, stopped_phrase
from services.agent_models import ChoosableModel
from services.agents import (
    AgentCatalog,
    AgentDefinition,
    AgentNameError,
    normalize_agent_name,
)
from services.agents.definition import WorkspacePolicy
from services.agents.thread import (
    as_thread,
    may_delegate,
    resolve_thread_agent,
    spawned_brief,
    thread_choice,
)
from services.conversations import ConversationBinding, ConversationStore, ModelChoice
from services.permissions import DEFAULT_PERMISSION, permission_level, stricter_permission
from services.projects import ProjectStore, WorktreeManager
from services.projects.repo import WorktreeError, child_branch_for
from services.projects.worktree import WorktreeBusyError
from services.registry import ModelRegistry
from services.settings_store import (
    SettingsStore,
    get_subagent_limit,
)
from services.subagent_store import LIVE_STATUSES, SubagentStore
from services.subagents.callsigns import (
    allocate,
    fold,
    next_serial,
    resolve,
    stem_of,
    with_serial,
)
from services.subagents.launcher import (
    PARENT_ADDRESS,
    ROOT_HANDLE,
    ChildWorktree,
    FiledReport,
    LaunchedSubagent,
    Recipient,
    SubagentLauncher,
    SubagentParent,
    SubagentUnavailableError,
    SubagentView,
)
from services.subagents.models import spawn_model
from services.subagents.stopper import Stopped
from services.workspace import DELEGATION_SEP, split_workspace_key

from ._subagent_stop import SubagentStopper
from ._subagent_wake import OPERATOR_STOPPED, RESPAWN_HINT, SubagentWake

logger = logging.getLogger(__name__)

#: The run kind a spawned agent's first turn is submitted under: foreground for the model,
#: background for the operator (``runs/lanes.py``).
SUBAGENT_KIND = "linked"

#: How many agents a tree runs at once when the operator has set no cap.
DEFAULT_MAX_CONCURRENT = 8

#: How much of a task is kept as the conversation's name.
_TITLE_MAX_CHARS = 80

#: Words ``to`` reads as an address rather than a handle, so no agent may be called them.
_RESERVED_HANDLES: frozenset[str] = frozenset({PARENT_ADDRESS, ROOT_HANDLE})


@dataclass(frozen=True)
class _Position:
    """Where a thread sits in its delegation tree."""

    #: The tree's root thread. Empty for a run with no thread of its own.
    root: str
    #: 0 for the root, 1 for the agents it spawned, and so on.
    depth: int
    #: The thread's own record, when another agent spawned it.
    record: SubagentRecord | None


class ConversationSubagents(SubagentLauncher):
    """Spawned agents, launched and reached as ordinary conversations.

    Constructed at wiring time because a tool runs deep inside a Run and has no other way
    to reach turn composition.
    """

    def __init__(
        self,
        ctx: HarnessContext,
        records: SubagentStore,
        wake: SubagentWake,
        stopper: SubagentStopper,
    ) -> None:
        self._ctx: HarnessContext = ctx
        self._records: SubagentStore = records
        self._wake: SubagentWake = wake
        self._stopper: SubagentStopper = stopper
        self._conversations: ConversationStore = ctx.services.get(ConversationStore)
        self._models: ModelRegistry = ctx.services.get(ModelRegistry)
        self._runs: RunRegistry = ctx.services.get(RunRegistry)
        self._settings: SettingsStore = ctx.services.get(SettingsStore)
        self._agents: AgentCatalog = ctx.services.get(AgentCatalog)
        #: Handles and folded callsigns chosen but not yet recorded, as (owner, root, name).
        #: A launch picks its names before a whole turn is composed and records them after,
        #: so concurrent launches in one step consult these as well as the register.
        self._reserved: set[tuple[str, str, str]] = set()
        self._reserve_lock: asyncio.Lock = asyncio.Lock()
        self._turns: UnattendedTurns = UnattendedTurns(ctx)
        self._composer: ThreadComposer = self._turns.composer
        register_recompose(self._runs, SUBAGENT_KIND, self._recompose)

    async def _recompose(self, facts: ParkedFacts) -> Recomposed:
        """A parked sub-agent turn's agent, from the definition its thread names. A tree's
        depth is read off its record, so the agent is offered what it was at launch."""
        row = (
            await self._records.by_child(facts.conversation_id)
            if facts.conversation_id is not None
            else None
        )
        return await self._composer.recompose(
            facts, kind=SUBAGENT_KIND, depth=row.depth if row is not None else 1
        )

    # -- spawning ------------------------------------------------------------------

    @override
    async def launch(
        self,
        owner_id: str,
        agent: AgentDefinition,
        task: str,
        *,
        handle: str,
        parent: SubagentParent | None = None,
        worktree: bool = False,
        model: ChoosableModel | None = None,
    ) -> LaunchedSubagent:
        task = task.strip()
        if not task:
            raise SubagentUnavailableError(
                "the task is empty",
                kind="retry",
                hints=["say what to do, where to start, and what a finished answer looks like"],
            )
        parent = parent or SubagentParent()
        thread = parent.conversation_id or ""
        position = await self._position(owner_id, thread)
        binding, spawner = await self._spawner(owner_id, thread)
        self._check_depth(spawner, position)
        await self._check_capacity(owner_id, position.root)
        handle, callsign = await self._names_for(owner_id, position.root, handle, agent)
        try:
            return await self._launch(
                owner_id,
                agent,
                task,
                handle=handle,
                callsign=callsign,
                parent=parent,
                position=position,
                worktree=worktree,
                model=model,
                parent_choice=thread_choice(binding, spawner) if thread else ModelChoice(),
            )
        finally:
            async with self._reserve_lock:
                self._reserved.discard((owner_id, position.root, handle))
                self._reserved.discard((owner_id, position.root, fold(callsign)))
                self._reserved.discard((owner_id, position.root, fold(stem_of(callsign))))

    async def _launch(
        self,
        owner_id: str,
        agent: AgentDefinition,
        task: str,
        *,
        handle: str,
        callsign: str,
        parent: SubagentParent,
        position: _Position,
        worktree: bool,
        model: ChoosableModel | None,
        parent_choice: ModelChoice,
    ) -> LaunchedSubagent:
        began = time.monotonic()
        chain, _ = await self._models.get_role_binding(owner_id, "subagent")
        chosen = spawn_model(agent, model, role_bound=bool(chain), parent=parent_choice)
        try:
            models = await resolve_choice(self._models, chosen.choice, owner_id=owner_id)
        except Exception as exc:
            raise SubagentUnavailableError(
                "no usable model is configured for it",
                kind="unavailable",
                cause=str(exc),
                hints=["do the work yourself"],
            ) from exc
        choice = await self._fixed(owner_id, chosen.choice, models)

        # Capped by the spawning thread: one approved launch must not buy an unchosen level.
        permission = permission_level(agent.permission_ceiling or DEFAULT_PERMISSION)
        if parent.permission is not None:
            permission = stricter_permission(parent.permission, permission)

        depth = position.depth + 1
        # No one is in its conversation, so it isn't offered tools that wait for someone.
        disabled = await self._composer.disabled(
            owner_id,
            kind=SUBAGENT_KIND,
            vision=models.vision,
            applied=as_thread(agent, ConversationBinding()),
            depth=depth,
        )
        # Refuse rather than degrade: without its core capability an agent answers from
        # memory and reads as though it did the work.
        withheld = {
            tool for tool in agent.required if tool in disabled or not agent.tools.permits(tool)
        }
        if withheld:
            raise SubagentUnavailableError(
                f"`{agent.name}` needs {', '.join(sorted(withheld))}, which "
                + f"{'is' if len(withheld) == 1 else 'are'} switched off or unavailable",
                kind="unavailable",
                hints=["spawn an agent that works without it, or do the work yourself"],
            )

        policy = _isolation(agent.workspace, worktree=worktree)
        delegation_id = f"s-{secrets.token_hex(4)}"
        base = parent.workspace_key or parent.conversation_id or ""
        if not base:
            if policy == "isolated":
                raise SubagentUnavailableError(
                    "this run has no thread, so there is no project to cut a worktree from",
                    kind="retry",
                    hints=["spawn it without `worktree`, or do the work here"],
                )
            policy = "own"
        base_ref = (
            await self._cut_worktree(owner_id, parent, base, delegation_id)
            if policy == "isolated"
            else None
        )
        workspace_key = _workspace_key(base, policy, delegation_id)

        thread = parent.conversation_id or ""
        conversation_id = await self._conversations.create_conversation(
            owner_id,
            title=_title_for(callsign, handle, task),
            project_id=parent.project_id,
            permission=permission,
            agent_name=agent.name,
            parent_id=thread or None,
            workspace_key=workspace_key,
            # Hidden from the session list until the operator opens it.
            ephemeral=True,
            model_choice=choice,
        )
        # Read back as every later turn reads it (`ConversationBinding.leases_from`).
        stored = await self._conversations.binding(conversation_id)
        binding = replace(
            stored,
            permission=permission,
            tools=agent.tools,
            permission_ceiling=permission,
        )
        root = position.root or thread
        self._wake.remember_root(conversation_id, root)

        run_id = uuid4().hex
        # Before the run exists: one that ends at once is reported through its row.
        await self._records.record(
            subagent_id=run_id,
            owner_id=owner_id,
            parent_conversation_id=thread,
            root_conversation_id=root,
            depth=depth,
            child_conversation_id=conversation_id,
            run_id=run_id,
            parent_run_id=parent.run_id,
            spec_name=agent.name,
            handle=handle,
            agent_class=agent.agent_class,
            callsign=callsign,
            task=task,
            workspace_policy=policy,
            workspace_key=workspace_key,
            delegation_id=delegation_id if policy == "isolated" else None,
            project_id=parent.project_id,
            base_ref=base_ref,
            ledger_prompt_message_id=parent.ledger_prompt_message_id,
            model_label=models.label,
            model_source=chosen.source,
        )
        try:
            _ = await self._turns.submit(
                run_id=run_id,
                prompt=task,
                conversation_id=conversation_id,
                models=models,
                instruction_providers=(
                    *self._ctx.instruction_providers,
                    spawned_brief(agent, policy),
                ),
                disabled_tools=disabled,
                binding=binding,
                owner_id=owner_id,
                kind=SUBAGENT_KIND,
                ephemeral=True,
                max_requests=agent.max_requests,
                ledger_prompt_message_id=parent.ledger_prompt_message_id,
            )
        except BaseException:
            await self._records.forget([run_id])
            raise
        stopped_by = self._stopper.stopped_since(thread, began) if thread else None
        if stopped_by is not None:
            # Its parent was stopped while this was being composed; the sweep missed it.
            row = await self._records.by_child(conversation_id)
            if row is not None:
                _ = await self._stopper.stop_rows(owner_id, [row], stopped_by, caller=thread)
        return LaunchedSubagent(
            subagent_id=run_id,
            conversation_id=conversation_id,
            run_id=run_id,
            name=agent.name,
            handle=handle,
            callsign=callsign,
            agent_class=agent.agent_class,
            task=task,
        )

    async def _fixed(self, owner_id: str, choice: ModelChoice, models: TurnModels) -> ModelChoice:
        """What the child saves: a choice naming only a role becomes the model it resolved
        to, so a later rebind can't move the child. A role bound to a chain of several
        endpoints stays a role, since fixing one would drop the operator's failover."""
        if choice.endpoint_id is not None or models.endpoint is None:
            return choice
        chain, _ = await self._models.get_role_binding(owner_id, choice.role)
        if len(chain) > 1:
            return choice
        return ModelChoice(endpoint_id=models.endpoint.id, model=models.model_name)

    def _check_depth(self, spawner: AgentDefinition, position: _Position) -> None:
        if not spawner.can_delegate:
            raise SubagentUnavailableError(
                f"`{spawner.name}` is not allowed to delegate",
                kind="refused",
                hints=["do the work yourself"],
            )
        if not may_delegate(spawner, position.depth, self._ctx.settings.agent_max_depth):
            raise SubagentUnavailableError(
                "the delegation tree is already as deep as it may grow, so you cannot "
                + "spawn agents of your own",
                kind="refused",
                hints=["do the work yourself, or message `parent` if it needs splitting further"],
            )

    async def _spawner(
        self, owner_id: str, thread: str
    ) -> tuple[ConversationBinding, AgentDefinition]:
        """The spawning thread's binding and the agent it runs; the default agent for a run
        with no thread."""
        if not thread:
            return ConversationBinding(), await self._agents.resolve(owner_id, None)
        binding = await self._conversations.binding(thread)
        applied = await resolve_thread_agent(
            self._agents,
            owner_id,
            binding,
            thread,
            projects=self._ctx.services.get_optional(ProjectStore),
            worktrees=self._ctx.services.get_optional(WorktreeManager),
        )
        return binding, applied.agent

    async def _names_for(
        self, owner_id: str, root: str, requested: str, agent: AgentDefinition
    ) -> tuple[str, str]:
        """The handle and callsign this agent answers to, unique in its tree and claimed before
        returning so concurrent launches can't both take them. A clashing handle is suffixed
        (``explorer-2``), not refused. Handles and callsigns share one namespace, so a
        reference never fits one agent's handle and another's callsign."""
        try:
            base = normalize_agent_name(requested) if requested.strip() else agent.name
        except AgentNameError as exc:
            raise SubagentUnavailableError(
                str(exc), kind="retry", hints=["name it for the job, like `helper-function-finder`"]
            ) from exc
        async with self._reserve_lock:
            rows = await self._records.tree(root, owner_id)
            reserved = {
                name for owner, tree, name in self._reserved if owner == owner_id and tree == root
            }
            handles = {fold(row.handle) for row in rows if row.handle}
            stems = {fold(stem_of(row.callsign)) for row in rows if row.callsign}
            live = {
                fold(stem_of(row.callsign))
                for row in rows
                if row.callsign and row.status in LIVE_STATUSES
            }
            taken = handles | stems | reserved | _RESERVED_HANDLES
            handle = base
            suffix = 2
            while handle in taken:
                handle = f"{base}-{suffix}"
                suffix += 1
            stem = allocate(agent.agent_class, live | handles | reserved | {handle}, avoid=stems)
            self._reserved.add((owner_id, root, handle))
            if not stem:
                return handle, ""
            # A launch in flight has no row yet, so its claimed serial is counted from here.
            pool = {fold(entry) for entry in CLASSES[agent.agent_class].callsigns}
            claimed = [
                name
                for owner, _, name in self._reserved
                if owner == owner_id and fold(stem_of(name)) in pool
            ]
            try:
                carried = await self._records.callsigns_of(owner_id, agent.agent_class)
                callsign = with_serial(stem, next_serial([*carried, *claimed]))
            except BaseException:
                self._reserved.discard((owner_id, root, handle))
                raise
            self._reserved.add((owner_id, root, fold(stem)))
            self._reserved.add((owner_id, root, fold(callsign)))
            return handle, callsign

    async def _check_capacity(self, owner_id: str, root: str) -> None:
        """Refuse a launch over the operator's cap. A parked agent counts: it waits on a person."""
        limit = await get_subagent_limit(self._settings, owner_id) or DEFAULT_MAX_CONCURRENT
        running = len(await self._records.live(owner_id, root_conversation_id=root))
        if running < limit:
            return
        raise SubagentUnavailableError(
            f"{running} agents are already working in this tree, which is the most allowed "
            + "at once",
            kind="refused",
            hints=[
                "wait for a running agent's report before spawning another, and do not retry "
                + "this: each report reaches you as it finishes",
                "carry on with whatever does not depend on them, or end your turn",
            ],
        )

    async def _cut_worktree(
        self, owner_id: str, parent: SubagentParent, base: str, delegation_id: str
    ) -> str:
        """Cut a worktree from where the parent works (its own worktree, else the checkout),
        returning the commit it starts at."""
        projects = self._ctx.services.get_optional(ProjectStore)
        worktrees = self._ctx.services.get_optional(WorktreeManager)
        if not parent.project_id:
            raise SubagentUnavailableError(
                "this thread is not filed under a project, so there is no project to "
                + "cut a worktree from",
                kind="retry",
                hints=["spawn it without `worktree`; it shares your scratch either way"],
            )
        if projects is None or worktrees is None:
            raise SubagentUnavailableError(
                "worktrees are unavailable in this deployment",
                kind="unavailable",
                hints=["spawn it without `worktree` to have it work in your files"],
            )
        holder, parent_delegation = split_workspace_key(base)
        try:
            project = await projects.get(owner_id, parent.project_id)
            root = Path(project.root_path)
            if parent_delegation is not None:
                source = worktrees.reopen_child(
                    project_id=parent.project_id,
                    conversation_id=holder,
                    delegation_id=parent_delegation,
                )
            elif parent.worktree:
                source = await worktrees.acquire(
                    project_id=parent.project_id,
                    root=root,
                    base_ref=project.base_ref,
                    conversation_id=holder,
                )
            else:
                source = None
            state = await worktrees.cut_child(
                project_id=parent.project_id,
                root=root,
                conversation_id=holder,
                delegation_id=delegation_id,
                source=source,
            )
        except (WorktreeError, WorktreeBusyError, InvalidInputError, NotFoundError) as exc:
            raise SubagentUnavailableError(
                "could not cut a worktree for it",
                kind="failed",
                cause=str(exc),
                hints=["spawn it without `worktree` to have it work in your files"],
            ) from exc
        return state.base_ref

    # -- reaching agents in the tree -----------------------------------------------

    @override
    async def recipient(self, owner_id: str, conversation_id: str, to: str) -> Recipient:
        position = await self._position(owner_id, conversation_id)
        address = _address(to)
        if address == PARENT_ADDRESS:
            if position.record is None or not position.record.parent_conversation_id:
                raise SubagentUnavailableError(
                    "no agent spawned this thread, so it has no parent to message",
                    kind="retry",
                    hints=["call agents_list for the agents of your tree"],
                )
            target = position.record.parent_conversation_id
            parent = await self._records.by_child(target)
            found = Recipient(
                target,
                parent.handle if parent else ROOT_HANDLE,
                parent.spec_name if parent else None,
                upward=True,
            )
        elif address == ROOT_HANDLE:
            found = Recipient(position.root, ROOT_HANDLE, None, upward=True)
        else:
            row = await self._resolve(owner_id, position.root, address)
            found = Recipient(
                row.child_conversation_id,
                row.handle,
                row.spec_name,
                upward=await self._is_above(row.child_conversation_id, position.record),
            )
        if not found.conversation_id or found.conversation_id == conversation_id:
            raise SubagentUnavailableError(
                f"`{to}` is you; there is nobody to send it to",
                kind="retry",
                hints=["call agents_list for the agents of your tree"],
            )
        return found

    @override
    async def message(
        self,
        owner_id: str,
        conversation_id: str,
        to: str,
        text: str,
        *,
        ledger_prompt_message_id: str | None = None,
        ledger_thread: str | None = None,
    ) -> str:
        text = text.strip()
        if not text:
            raise SubagentUnavailableError(
                "the message is empty", kind="retry", hints=["write what it needs to know"]
            )
        position = await self._position(owner_id, conversation_id)
        sender = position.record.handle if position.record else ROOT_HANDLE
        found = await self.recipient(owner_id, conversation_id, to)
        delivered = await self._wake.deliver(
            owner_id,
            found.conversation_id,
            text,
            source="agent",
            sender=sender,
            ledger_prompt_message_id=ledger_prompt_message_id,
            ledger_thread=ledger_thread,
        )
        if not delivered:
            cause = self._wake.stop_cause(found.conversation_id)
            hints: list[str] = []
            if cause is StopCause.operator:
                hints.append(OPERATOR_STOPPED)
            elif cause is StopCause.parent:
                hints.append(RESPAWN_HINT)
            raise SubagentUnavailableError(
                f"`{found.label}` was {stopped_phrase(cause)}, so nothing will read this",
                kind="failed",
                hints=hints,
            )
        return found.label

    @override
    async def file_report(
        self, owner_id: str, conversation_id: str, run_id: str, report: FiledReport
    ) -> str:
        position = await self._position(owner_id, conversation_id)
        if position.record is None:
            raise SubagentUnavailableError(
                "no agent spawned this thread, so there is nobody to report to",
                kind="unavailable",
                hints=["give your answer in your reply instead"],
            )
        self._wake.file(run_id, report)
        parent = await self._records.by_child(position.record.parent_conversation_id)
        return parent.handle if parent is not None else ROOT_HANDLE

    @override
    async def may_end_unreported(self, owner_id: str, conversation_id: str, run_id: str) -> bool:
        return await self._wake.may_end_unreported(owner_id, conversation_id, run_id)

    @override
    async def read(self, owner_id: str, conversation_id: str, handle: str) -> SubagentView:
        position = await self._position(owner_id, conversation_id)
        view = self._live_view(await self._resolve(owner_id, position.root, handle))
        if view.summary is None and view.status in {"queued", "running", "blocked"}:
            view = replace(view, latest_answer=await self._latest_answer(view.conversation_id))
        return view

    @override
    async def stop(self, owner_id: str, conversation_id: str, handle: str) -> Stopped:
        position = await self._position(owner_id, conversation_id)
        row = await self._resolve(owner_id, position.root, handle)
        if not await self._is_below(row, conversation_id):
            raise SubagentUnavailableError(
                f"`{row.handle}` was not spawned by you or by an agent below you, so it is "
                + "not yours to stop",
                kind="refused",
                hints=["message it, or its parent, instead"],
            )
        rows = [row, *await self._records.descendants(row.child_conversation_id, owner_id)]
        return await self._stopper.stop_rows(
            owner_id, rows, StopCause.parent, caller=conversation_id
        )

    @override
    async def tree(self, owner_id: str, conversation_id: str) -> list[SubagentView]:
        position = await self._position(owner_id, conversation_id)
        rows = await self._records.tree(position.root, owner_id)
        return [self._live_view(row) for row in rows]

    @override
    async def below(self, owner_id: str, conversation_id: str) -> list[SubagentView]:
        rows = await self._records.descendants(conversation_id, owner_id)
        return [self._with_branch(row, self._live_view(row)) for row in rows]

    @override
    async def awaiting_reports(self, owner_id: str, conversation_id: str) -> bool:
        return bool(await self.working_children(owner_id, conversation_id))

    @override
    async def working_children(self, owner_id: str, conversation_id: str) -> list[SubagentView]:
        rows = await self._wake.working_children(owner_id, conversation_id)
        return [self._live_view(row) for row in rows]

    @override
    async def worktrees(self, owner_id: str, conversation_id: str) -> list[ChildWorktree]:
        rows = await self._records.children(conversation_id, owner_id)
        found = (self._child_worktree(row) for row in rows)
        return [child for child in found if child is not None]

    @override
    async def worktree(self, owner_id: str, conversation_id: str, handle: str) -> ChildWorktree:
        position = await self._position(owner_id, conversation_id)
        row = await self._resolve(owner_id, position.root, handle)
        if row.parent_conversation_id != conversation_id:
            raise SubagentUnavailableError(
                f"`{row.handle}` was not spawned by you, so its work is not yours to merge "
                + "or discard",
                kind="refused",
                hints=["the agent that spawned it decides"],
            )
        child = self._child_worktree(row)
        if child is None:
            raise SubagentUnavailableError(
                f"`{row.handle}` has no worktree open: it worked in your files, or its "
                + "worktree was already merged or discarded",
                kind="retry",
                hints=["call agents_list for your agents and their worktrees"],
            )
        return child

    def _child_worktree(self, row: SubagentRecord) -> ChildWorktree | None:
        """A record's worktree, if it was spawned into one that is still on disk."""
        worktrees = self._ctx.services.get_optional(WorktreeManager)
        if worktrees is None or not row.delegation_id or not row.project_id:
            return None
        holder, named = split_workspace_key(row.workspace_key or "")
        delegation = row.delegation_id
        if named != delegation:
            return None
        try:
            state = worktrees.reopen_child(
                project_id=row.project_id, conversation_id=holder, delegation_id=delegation
            )
        except WorktreeError:
            return None
        return ChildWorktree(
            handle=row.handle or row.spec_name,
            conversation_id=row.child_conversation_id,
            project_id=row.project_id,
            path=state.path,
            branch=state.branch,
            base_ref=row.base_ref or state.base_ref,
            holder_id=holder,
            delegation_id=delegation,
        )

    def _with_branch(self, row: SubagentRecord, view: SubagentView) -> SubagentView:
        """``view`` with the branch its worktree is on and what became of it; unchanged for an
        agent without one, and for one retired before outcomes were recorded."""
        if not row.delegation_id:
            return view
        holder, _ = split_workspace_key(row.workspace_key or "")
        branch = child_branch_for(holder, row.delegation_id)
        if self._child_worktree(row) is not None:
            return replace(view, branch=branch, branch_state="open")
        match row.worktree_outcome:
            case "merged" | "discarded" as outcome:
                return replace(view, branch=branch, branch_state=outcome)
            case _:
                return view

    async def _position(self, owner_id: str, conversation_id: str) -> _Position:
        if not conversation_id:
            return _Position(root="", depth=0, record=None)
        row = await self._records.by_child(conversation_id)
        if row is None or row.owner_id != owner_id:
            return _Position(root=conversation_id, depth=0, record=None)
        root = row.root_conversation_id or row.parent_conversation_id
        self._wake.remember_root(conversation_id, root)
        return _Position(root=root, depth=row.depth, record=row)

    async def _is_above(self, conversation_id: str, sender: SubagentRecord | None) -> bool:
        """Whether ``conversation_id`` is the thread of an agent above ``sender``."""
        current = sender
        while current is not None and current.parent_conversation_id:
            if current.parent_conversation_id == conversation_id:
                return True
            current = await self._records.by_child(current.parent_conversation_id)
        return False

    async def _is_below(self, row: SubagentRecord, conversation_id: str) -> bool:
        current: SubagentRecord | None = row
        while current is not None:
            if current.parent_conversation_id == conversation_id:
                return True
            if not current.parent_conversation_id:
                return False
            current = await self._records.by_child(current.parent_conversation_id)
        return False

    async def _resolve(self, owner_id: str, root: str, reference: str) -> SubagentRecord:
        """The agent of this tree a handle or callsign names, or a refusal naming it back."""
        return resolve(reference, await self._records.tree(root, owner_id))

    def _live_view(self, row: SubagentRecord) -> SubagentView:
        """A stored row, corrected by the agent's running turn if it has one."""
        run = self._runs.active_run_for(row.child_conversation_id, row.owner_id)
        if run is None or run.is_terminal:
            view = self._records.view(row)
            return replace(view, waiting_on="parent") if view.status == "blocked" else view
        metrics = run.metrics
        match run.status:
            case RunStatus.awaiting_input:
                status = "blocked"
            case RunStatus.queued:
                status = "queued"
            case _:
                status = "running"
        view = self._records.view(
            row,
            status=status,
            context_used=getattr(metrics, "context_used", None) if metrics else None,
            context_window=run.context_window,
        )
        # A message from the operator starts a finished agent without reopening its row, so
        # the row still holds the last run and when it ended.
        return replace(
            view,
            run_id=run.id,
            waiting_on=awaiting_kind(run),
            started_at=run.created_at if row.ended_at is not None else view.started_at,
            ended_at=None,
        )

    async def _latest_answer(self, conversation_id: str) -> str | None:
        turns = await self._conversations.messages_view(conversation_id)
        return next(
            (t.content for t in reversed(turns) if t.role == "assistant" and t.content), None
        )


def _address(to: str) -> str:
    try:
        return normalize_agent_name(to)
    except AgentNameError:
        return to.strip()


def _isolation(declared: WorkspacePolicy, *, worktree: bool) -> WorkspacePolicy:
    """Where this launch works: in a worktree of its own when asked for one or when its
    definition declares it, else where the definition says."""
    return "isolated" if worktree else declared


def _workspace_key(base: str, policy: WorkspacePolicy, delegation_id: str) -> str:
    """The key naming this agent's workspace. ``own`` is the empty key (every run reads it
    as its own conversation's); a worktree is named under the thread atop the parent's
    workspace, whose scratch it shares."""
    if policy == "own":
        return ""
    if policy == "shared":
        return base
    return f"{split_workspace_key(base)[0]}{DELEGATION_SEP}{delegation_id}"


def _title_for(callsign: str, handle: str, task: str) -> str:
    """The agent's thread name, ``CALLSIGN · handle: task`` on one line."""
    folded = " ".join(task.split())
    title = f"{callsign} · {handle}: {folded}" if callsign else f"{handle}: {folded}"
    if len(title) <= _TITLE_MAX_CHARS:
        return title
    return title[: _TITLE_MAX_CHARS - 1] + "…"
