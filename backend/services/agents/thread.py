"""Running an agent as a thread's own.

A thread names its agent; every turn on it — the operator's, a wake carrying a sub-agent's
report, a compaction written on the turn's agent — resolves that name here and runs under
what it says: its brief, its tools, its ceiling. One mapping, so none of those turns can
run a different agent than the others.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path

from core.exceptions import NotFoundError
from services.agents.catalog import AgentCatalog, lower_of
from services.agents.definition import DEFAULT_AGENT, AgentDefinition, WorkspacePolicy
from services.conversations import ConversationBinding, ModelChoice
from services.permissions import permission_level, stricter_permission
from services.projects import ProjectStore, WorktreeManager
from services.projects.tree import thread_tree
from services.subagents.briefing import brief_for, policy_of

#: The tools that hand work to another agent, withheld from one that may not delegate.
DELEGATION_TOOLS: frozenset[str] = frozenset({"agents_spawn"})

type InstructionProvider = Callable[[object], Awaitable[str]]


@dataclass(frozen=True)
class ThreadAgent:
    agent: AgentDefinition
    #: The thread's binding with the agent's tools applied and its level capped.
    binding: ConversationBinding
    #: Tools the agent withholds from the turn on top of the operator's own set.
    withheld: frozenset[str]
    #: The agent's brief, when it has one.
    instructions: tuple[InstructionProvider, ...]


async def resolve_thread_agent(
    catalog: AgentCatalog,
    owner_id: str,
    binding: ConversationBinding,
    conversation_id: str | None,
    *,
    projects: ProjectStore | None = None,
    worktrees: WorktreeManager | None = None,
) -> ThreadAgent:
    """The agent this thread runs, applied to its binding."""
    root = await _project_root(projects, worktrees, owner_id, binding, conversation_id)
    agent = await catalog.resolve(owner_id, binding.agent_name, project_root=root)
    return as_thread(agent, binding)


def thread_choice(binding: ConversationBinding, agent: AgentDefinition) -> ModelChoice:
    """The model a thread's turns run on: the one fixed at its launch, else its agent's
    pin over ``main``."""
    if binding.model_choice is not None:
        return binding.model_choice
    return ModelChoice(endpoint_id=agent.endpoint_id, model=agent.model)


def agent_is_gone(applied: ThreadAgent, binding: ConversationBinding) -> bool:
    """Whether the thread's named agent no longer resolves, so ``applied`` is the default
    standing in for it."""
    return applied.agent.name != (binding.agent_name or DEFAULT_AGENT)


def as_thread(agent: AgentDefinition, binding: ConversationBinding) -> ThreadAgent:
    ceiling = (
        None if agent.permission_ceiling is None else permission_level(agent.permission_ceiling)
    )
    permission = binding.permission
    if ceiling is not None:
        permission = stricter_permission(permission, ceiling)
    return ThreadAgent(
        agent=agent,
        binding=replace(
            binding, tools=agent.tools, permission=permission, permission_ceiling=ceiling
        ),
        withheld=frozenset() if agent.can_delegate else DELEGATION_TOOLS,
        instructions=_instructions(agent, binding),
    )


def _instructions(
    agent: AgentDefinition, binding: ConversationBinding
) -> tuple[InstructionProvider, ...]:
    """The agent's brief. A spawned thread gets the whole standing brief its first turn had,
    on every later turn too, since nothing about being a sub-agent wears off."""
    if binding.spawned:
        policy = policy_of(binding.workspace_key, shared=binding.shares_workspace)
        return (spawned_brief(agent, policy),)
    return (_brief(agent.instructions),) if agent.instructions else ()


def spawned_brief(agent: AgentDefinition, policy: WorkspacePolicy) -> InstructionProvider:
    """A spawned agent's standing brief, the same on its launch turn and every later one."""
    ceiling = agent.permission_ceiling
    return _brief(
        brief_for(
            agent.instructions,
            policy,
            agent.agent_class,
            read_only=ceiling is not None and permission_level(ceiling) == "plan",
            delegates=agent.can_delegate,
        )
    )


def may_delegate(agent: AgentDefinition, depth: int, limit: int) -> bool:
    """Whether ``agent``, running ``depth`` levels below its tree's root, may spawn agents
    of its own. ``limit`` is the installation's deepest tree; a definition may lower it."""
    bound = lower_of(agent.max_depth, limit)
    return agent.can_delegate and depth < (limit if bound is None else bound)


def _brief(text: str) -> InstructionProvider:
    async def agent_brief_instructions(_ctx: object) -> str:
        return text

    return agent_brief_instructions


async def _project_root(
    projects: ProjectStore | None,
    worktrees: WorktreeManager | None,
    owner_id: str,
    binding: ConversationBinding,
    conversation_id: str | None,
) -> Path | None:
    if projects is None or binding.project_id is None:
        return None
    try:
        project = await projects.get(owner_id, binding.project_id)
    except NotFoundError:
        return None
    root = Path(project.root_path)
    if worktrees is None:
        return root
    return await thread_tree(
        root, worktrees.path_for(binding.project_id), binding.worktree, conversation_id
    )
