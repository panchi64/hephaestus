"""The agent's own task list — the checklist the operator watches it work through.

``pydantic_ai_harness.Planning`` owns the tools and their machinery; we supply the storage
(``services/task_list`` — sealed, per-conversation), the surface, and the names.

**This is not the plan.** A *plan* here is the written document a Plan-level turn produces
for the operator to approve (``tools/plan.py``); this is the running checklist the agent
keeps for itself while it works, at every level. They were one thing under one word, which
is why the word is spent carefully now: nothing in this module says "plan" to the model.

**Registered as a toolset, not as a capability, on purpose.** The capability form injects
the list through its own request hook and puts the tools outside the operator-toggleable
catalog (``tools/catalog.py``). So only the toolset comes from the capability, and
``agent/state.py`` states the list in history.

**One tool.** ``write`` replaces the whole list, so every status change is a rewrite, and
history already states the list, so there is nothing to read back.

**It is renamed on the way out** (:data:`UPSTREAM`). The harness registers it as
``write_plan`` and validates any allowlist against that, so the name cannot be chosen
upstream; prefixed it would reach the model as ``tasks_write_plan``. The toolset maps the
name in ``get_tools`` and back in ``call_tool``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import cast, override

from pydantic_ai import AbstractToolset, ModelRetry, RunContext, Tool, ToolReturn, ToolsetTool
from pydantic_ai_harness.planning import InMemoryPlanStore, PlanItem, Planning, TaskStatus
from pydantic_ai_harness.planning import PlanStore as TaskStoreProtocol

from core.bounded import BoundedDict
from core.diagnostics import render_tool_error
from services.task_list import ConversationTasks, ConversationTaskStore, render_tasks

from .deps import PromptContextRequest, RunDeps
from .describe import registered_tools
from .harness_events import attributable

_PREAMBLE = (
    "Your task list for this conversation, as the operator sees it. Keep it current: mark "
    "a task `in_progress` when you start it and `completed` when it is done."
)


# One bound toolset per conversation, kept because building one registers the tools and
# generates their schemas. Bounded so a long-lived process doesn't retain an entry for
# every thread ever opened.
_MAX_BOUND = 64

#: Our name for each harness tool. The keys are what the model is offered (prefixed by the
#: category, so ``tasks_write``); the values are what the harness registered and the only
#: names it will answer to. The harness validates both the allowlist and the description
#: keys against the tools it registers, so a rename upstream fails loudly here instead of
#: silently offering more than we intended.
UPSTREAM = {"write": "write_plan"}

#: The inverse, for mapping a call back to the name the harness knows.
LOCAL = {upstream: local for local, upstream in UPSTREAM.items()}

DESCRIPTIONS = {
    "write_plan": (
        "Replaces this conversation's task list, which the operator watches beside the "
        "chat. Use it for work that spans many steps or keeps the operator waiting: write "
        "the steps before starting, mark exactly one `in_progress` as you work, and mark "
        "each `completed` as soon as it is done, not in a batch at the end. Add steps you "
        "discover. Skip it for quick work.\n\n"
        "Pass the whole list on every call, finished tasks included, because the call "
        "replaces what was there. `completed` tells the operator a task is done, so it "
        "waits until the task's tests pass and nothing of it is missing. End no turn with "
        "an item open: finish it, or mark it `cancelled` and say why; an answer that "
        "leaves one open is sent back once.\n\n"
        "This is not the plan from plan mode. That is a document the operator approves; "
        "on approval its steps become this list.\n\n"
        "Returns the list as stored, with a progress line."
    ),
}


UNCHANGED_NOTE = (
    "This is the same list as before, so nothing moved. A task passed without a `status` is "
    "stored as `pending`; set `status` on each one that has started or finished."
)


def _stated(items: Sequence[PlanItem]) -> list[tuple[str, TaskStatus]]:
    """What the operator sees of a list; ids are left out, since a rewrite makes new ones."""
    return [(item.content, item.status) for item in items]


def _noted_unchanged(result: object) -> object:
    if not isinstance(result, ToolReturn):
        return result
    written = cast(ToolReturn[object], result)
    return replace(written, return_value=f"{written.return_value}\n\n{UNCHANGED_NOTE}")


def _planning_toolset(store: TaskStoreProtocol) -> AbstractToolset[RunDeps]:
    toolset = _planning(store).get_toolset()
    assert isinstance(toolset, AbstractToolset)
    return toolset


def _planning(store: TaskStoreProtocol) -> Planning[RunDeps]:
    """A ``Planning`` over ``store``, narrowed to the one tool we offer."""
    return Planning[RunDeps](
        store_resolver=lambda _ctx: store,
        tools=tuple(UPSTREAM.values()),
        descriptions=DESCRIPTIONS,
    )


def _store_for(ctx: RunContext[RunDeps]) -> TaskStoreProtocol:
    """The store this run's tasks live in — sealed and per-conversation where there is
    one, in memory for the life of the run where there isn't."""
    tasks = ctx.deps.caps.get_optional(ConversationTasks)
    conversation_id = ctx.deps.conversation_id
    if tasks is None or conversation_id is None:
        # No conversation to key on (a one-off run), or no store wired: keep the list in
        # memory. The tools still work; the list simply doesn't outlive the run.
        return InMemoryPlanStore()
    return ConversationTaskStore(
        tasks,
        owner_id=ctx.deps.run.owner_id,
        conversation_id=conversation_id,
        run=ctx.deps.run,
    )


@dataclass
class _Binding:
    toolset: AbstractToolset[RunDeps]
    store: TaskStoreProtocol
    #: ``toolset``'s resolved tools, fixed for its lifetime and evicted with it.
    tools: dict[str, ToolsetTool[RunDeps]] | None = None


class ConversationTaskToolset(AbstractToolset[RunDeps]):
    """The ``tasks`` category, rebound to whichever conversation is asking.

    **The rebinding is the whole point.** ``Planning.resolve_store`` memoises its store on
    the capability instance the first time it is asked, and a category object is built once
    for the whole app — so a single shared capability would hand *every* conversation the
    first one's tasks: thread B would read and overwrite thread A's list. Registering the
    capability's toolset directly is only safe under ``for_run()``, the per-run clone hook
    that a toolset registration never reaches. So each conversation gets its own capability
    (hence its own memoised store), resolved here.

    Shaped like ``tools/files.py``: ``get_tools`` answers from a template, because a tool's
    definition doesn't depend on whose list it will touch — which keeps the offered set,
    the operator catalog and the enabled gate identical for every thread.

    It is also where the harness's names become ours (see the module note): every path out
    of here speaks :data:`UPSTREAM`'s keys, and every path back in speaks its values.
    """

    def __init__(self, template: AbstractToolset[RunDeps]) -> None:
        self._template: AbstractToolset[RunDeps] = template
        self._bound: BoundedDict[str, _Binding] = BoundedDict(_MAX_BOUND, refresh_on_read=True)

    @property
    @override
    def id(self) -> str:
        return "tasks"

    @property
    def tools(self) -> dict[str, Tool[RunDeps]]:
        """The static registry ``tools/catalog.py`` enumerates for the settings surface.

        Re-keyed like everything else here: the operator's tool list and the names the
        model is offered have to be the same words, or a tool switched off in settings
        would not be the tool withheld from the agent.
        """
        registry = registered_tools(self._template)
        return {LOCAL[name]: tool for name, tool in registry.items() if name in LOCAL}

    @override
    async def get_tools(self, ctx: RunContext[RunDeps]) -> dict[str, ToolsetTool[RunDeps]]:
        tools = await self._template.get_tools(ctx)
        return {
            local: replace(tool, tool_def=replace(tool.tool_def, name=local))
            for upstream, tool in tools.items()
            if (local := LOCAL.get(upstream)) is not None
        }

    @override
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, object],
        ctx: RunContext[RunDeps],
        tool: ToolsetTool[RunDeps],
    ) -> object:
        binding = self._for(ctx)
        # The store is cached with the toolset, but the run it emits on is per turn — point
        # it at the live one, or the second turn's updates stream onto a dead run.
        if isinstance(binding.store, ConversationTaskStore):
            binding.store.bind_run(ctx.deps.run)
        if binding.tools is None:
            binding.tools = await binding.toolset.get_tools(ctx)
        # Back to the harness's own name, and re-resolve against the bound toolset: the
        # tool handed in carries the template's function, which is wired to the template's
        # (unbound) store.
        upstream = UPSTREAM[name]
        # The planning tools' events carry `ctx.tool_name`, which must be the catalog's name.
        inward = attributable(ctx, f"{self.id}_{name}")
        before = _stated(await binding.store.get_items())
        result = cast(
            object,
            await binding.toolset.call_tool(upstream, tool_args, inward, binding.tools[upstream]),
        )
        # The harness's `write_plan` reports a refused update as a returned string.
        refused = "Plan not updated: "
        if isinstance(result, str) and result.startswith(refused):
            raise ModelRetry(
                render_tool_error(
                    f"`{self.id}_{name}` changed nothing", cause=result.removeprefix(refused)
                )
            )
        unchanged = before == _stated(await binding.store.get_items())
        return _noted_unchanged(result) if unchanged else result

    def _for(self, ctx: RunContext[RunDeps]) -> _Binding:
        # Keyed by conversation where there is one, else by run: a conversation's tasks
        # outlive its turns, a one-off run's do not.
        key = ctx.deps.conversation_id or f"run:{ctx.deps.run.id}"
        entry = self._bound.get(key)
        if entry is None:
            store = _store_for(ctx)
            entry = self._bound[key] = _Binding(_planning_toolset(store), store)
        return entry


def tasks_toolset() -> AbstractToolset[RunDeps]:
    """The ``tasks`` category — the model's write access to its own task list."""
    # The template's store is never read or written: only `call_tool` acts, and it always
    # rebinds first. It exists to carry the tool definitions.
    return ConversationTaskToolset(_planning_toolset(InMemoryPlanStore()))


async def tasks_context(req: PromptContextRequest) -> str:
    """The current task list, or ``""`` when there is none."""
    tasks = req.caps.get_optional(ConversationTasks)
    if tasks is None or req.conversation_id is None:
        return ""
    items = await tasks.items(req.owner_id, req.conversation_id)
    # A list left from before the `tasks` category was disabled still shows: the work is open.
    if not items:
        return ""
    return f"{_PREAMBLE}\n\n{render_tasks(items)}"
