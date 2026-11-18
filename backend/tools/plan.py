"""Plan mode's two tools — enter it, and submit the plan for approval.

The plan is a file the agent writes at ``~/session/plan.md`` (``services/plan_file.py``);
at Plan the file tools write that file alone (``tools/files.py``).

The counterpart to ``tools/tasks.py``. That one is the running checklist the agent keeps
for itself at every level; this is the written document a Plan-level turn produces for the
operator to say yes to. They were one word and one feature once, which is why neither
module now uses the other's.

**The level moves from inside the run, and takes effect inside the turn.** Both
``plan_enter`` and an approved ``plan_submit`` change what the thread may do, and both do it
by writing the conversation row *and* by editing ``ctx.deps`` in place. The second half is
what makes it real immediately: ``RunDeps`` is a plain dataclass, and both gates in
``tools/toolsets.py`` re-read it on every model request, so the narrowed — or widened —
catalog lands on the very next request rather than next turn. Without it, ``plan_enter``
would be an announcement the model could ignore for the rest of the turn, and an approved
plan would be an agreement the model had no tools to carry out.

**``plan_submit`` raises ``ApprovalRequired`` from inside the call** rather than carrying
``requires_approval=True``, and the difference is load-bearing. The static marking defers
the call *before* the body runs, and the body is what records the plan — so the panel would
have nothing to render while the operator decided, and a reload mid-decision would find no
document. Raising from inside means the first invocation writes and announces the plan and
*then* parks; the re-invocation after an approval (``ctx.tool_call_approved``) is the one
that accepts it. The name is declared in ``GATED_TOOLS`` for the same reason every other
tool that gates this way declares itself: a name missing from that union is missing from the
operator's approval-scope vocabulary.

**Both are exempt from the level gate** (``services/permissions.PLANNING_TOOLS``).
``plan_enter`` only ever narrows, and ``plan_submit`` is held
by its own approval rather than by the level — which it has to be, since the level it would
be held by is the one it exists to end.
"""

from __future__ import annotations

from pydantic_ai import FunctionToolset, ModelRetry, RunContext
from pydantic_ai.exceptions import ApprovalRequired

from core.diagnostics import render_tool_error
from runs.lanes import is_attended
from services.home.paths import SESSION
from services.permissions import stricter_permission
from services.plan_file import PLAN_PATH, PLAN_SHAPE, PlanText, parse_plan
from services.plan_mode import ACTING_LEVEL, PLAN_SUBMIT_TOOL, PLANNING_LEVEL, Plan, PlanMode
from services.task_list import seeded_task_id

from .deps import RunDeps
from .failures import failed, unavailable
from .home import resolve_run_home


def render_plan(plan: Plan) -> str:
    """The plan as a compaction restores it: title, status, body and numbered steps."""
    steps = "\n".join(f"{i}. {step}" for i, step in enumerate(plan.steps, start=1))
    return f"# {plan.title}\n\n({plan.status})\n\n{plan.body}\n\n## Steps\n\n{steps}"


#: The conditionally-gated name this category contributes — it raises ``ApprovalRequired``
#: from inside the call, which no amount of inspection can discover.
GATED_TOOLS: frozenset[str] = frozenset({PLAN_SUBMIT_TOOL})

#: Why a tool here fails when plan mode is not wired (a stateless run, or a turn with no
#: conversation to key on). Plan mode belongs to a thread, and a park nobody can answer
#: is worse than a failure.
NO_THREAD = (
    "plan mode is not available in this run: it belongs to a conversation, and this one has none"
)

#: Why a turn that tries to plan in a run nobody is watching fails instead of stranding
#: itself. ``services/tool_policy.ATTENDED_ONLY_TOOLS`` withholds both tools from those
#: runs, so this is unreachable; a hung run is too costly to leave to one gate, and
#: ``plan_enter`` would also take away every tool the run could have finished with.
NO_OPERATOR = "no operator is available to approve a plan in this run, which is running unattended"

#: A submission is read from the session folder; without one there is nothing the panel
#: can show the operator, so nothing to decide about.
NO_SESSION = "a plan is submitted from the session folder, which this run lacks"

#: The store is also what the panel reads on a reload, so a plan that was not stored
#: cannot be put to the operator.
NO_RECORD = "this plan could not be stored, so it cannot be put to the operator"

_CARRY_ON = "carry the work out directly, and say what you assumed"


ENTERED = (
    "This conversation is now in plan mode: the one thing you can change is the plan, "
    f"at {PLAN_PATH}. Investigate by reading, and ask the operator with "
    "`ask_user_question` wherever the request is open to more than one reading or a "
    "choice is theirs to make — planning on a guess is what makes a plan need rewriting. "
    "Then write the plan and submit it with `plan_submit`."
)


def _unattended(ctx: RunContext[RunDeps]) -> bool:
    """Whether this run has nobody in front of it to answer a plan. See :data:`NO_OPERATOR`."""
    return not is_attended(ctx.deps.run.kind)


def retarget(ctx: RunContext[RunDeps], level: str) -> None:
    """Point this run's deps at ``level``, so the change binds for the rest of the turn.

    The conversation row is the durable half and the next turn reads it; this is the half
    that matters *now*: both gates in ``tools/toolsets.py`` re-read ``deps`` on every model
    request, so the narrowed — or widened — catalog lands on the next one.

    **One assignment, and `disabled_tools` is not touched.** It used to rebuild that set by
    subtracting the old level's withheld names and adding the new level's, which was wrong
    in a way nothing visible caught: the set is a *union* of six other sources and records
    no provenance, so subtracting the Plan set also lifted every other source's hold on the
    same names. Approving a plan handed back tools the operator had switched off by hand
    and shell tools to a thread whose mode must never reach the host. The level is read
    live at the gate instead (``services/tool_policy.py``), which leaves nothing to undo.

    Never past the thread's agent's ceiling: approving a plan widens the level, not the
    agent.
    """
    ctx.deps.permission = stricter_permission(level, ctx.deps.permission_ceiling or level)


async def _plan_file(deps: RunDeps) -> PlanText:
    """The plan the agent wrote; raises what to tell it when there is none to submit."""
    home = await resolve_run_home(deps)
    if home is None or home.mount(SESSION) is None:
        raise unavailable(NO_SESSION, hints=[_CARRY_ON])
    try:
        data = await home.backend.read_bytes(PLAN_PATH)
    except FileNotFoundError as exc:
        raise ModelRetry(
            render_tool_error(
                f"there is no plan at {PLAN_PATH} yet", hints=["write it there, then submit"]
            )
        ) from exc
    except (OSError, ValueError) as exc:
        raise failed(f"the plan at {PLAN_PATH} could not be read", cause=str(exc)) from exc
    parsed = parse_plan(data.decode("utf-8", errors="replace"))
    if parsed is None:
        raise ModelRetry(
            render_tool_error(
                f"{PLAN_PATH} is not shaped as a plan", hints=[f"it needs {PLAN_SHAPE}"]
            )
        )
    return parsed


def plan_toolset() -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool(name="enter")
    async def enter(ctx: RunContext[RunDeps], reason: str) -> str:
        """Switches this conversation into plan mode, where you investigate and write a
        plan for the operator to approve before anything changes.

        Use it when the operator asks for a plan, or when a request is ambiguous in a way
        only they can settle and acting on the wrong reading would waste a lot of work.
        Ordinary large work goes ahead without it, with a task list.

        From the next step on, every tool that changes anything is withdrawn until the
        operator approves a plan. Read the code and the files, ask with
        `ask_user_question` where the request is open or a choice is theirs, then call
        `plan_submit`. The operator sees the switch.

        Args:
            reason: One line on why this work needs a plan, shown to the operator.
        """
        plans = ctx.deps.caps.get_optional(PlanMode)
        conversation_id = ctx.deps.conversation_id
        if plans is None or conversation_id is None:
            raise unavailable(NO_THREAD, hints=["carry on and decide with your best judgment"])
        if _unattended(ctx):
            raise unavailable(NO_OPERATOR, hints=[_CARRY_ON])
        _ = await plans.enter(conversation_id, reason=reason, run=ctx.deps.run)
        retarget(ctx, PLANNING_LEVEL)
        return ENTERED

    @toolset.tool(name="submit")
    async def submit(ctx: RunContext[RunDeps]) -> str:
        """Submits `~/session/plan.md` for the operator's approval and pauses the turn
        until they answer. This is how a plan-mode turn ends.

        Write the plan there first, as instructions for the work ahead: a `# Title` line
        naming what it does, then why it is needed, the approach, which files change and
        how, what you found that would surprise the operator, and how you will verify it.
        End with a `## Steps` section: the ordered, concrete steps as a numbered list,
        each one piece of work you can mark done. The operator decides on this text, so
        make it as long as the work requires and describe the approach you chose.

        The operator approves, asks for changes, or rejects. On approval the conversation
        moves to the Auto level, the steps become its task list, and you carry the plan
        out in this same turn without asking whether to begin. On a request for changes,
        revise the file and submit again; the conversation stays in plan mode until they
        approve. Settle open questions with `ask_user_question` before you submit.
        """
        plans = ctx.deps.caps.get_optional(PlanMode)
        conversation_id = ctx.deps.conversation_id
        if plans is None or conversation_id is None:
            raise unavailable(NO_THREAD, hints=["carry on and decide with your best judgment"])
        if _unattended(ctx):
            raise unavailable(NO_OPERATOR, hints=[_CARRY_ON])
        owner_id = ctx.deps.run.owner_id
        if not ctx.tool_call_approved:
            written = await _plan_file(ctx.deps)
            # Record and announce first, *then* park: the panel renders the plan the
            # operator is being asked about, and it has to exist before they are asked.
            recorded = await plans.submit(
                owner_id,
                conversation_id,
                title=written.title,
                body=written.body,
                steps=written.steps,
                run=ctx.deps.run,
            )
            if recorded is None:
                # Nothing was stored and nothing was announced (a locked vault). Parking
                # anyway would put the turn in front of an operator with no plan on screen
                # to read — the panel would say there is none while the dock pointed at it
                # — and leave Stop as the only way out. Say so instead.
                raise unavailable(
                    NO_RECORD,
                    cause="the vault is locked",
                    hints=["ask the operator to unlock it, then submit again"],
                )
            raise ApprovalRequired()
        plan, level = await plans.approve(owner_id, conversation_id, run=ctx.deps.run)
        retarget(ctx, ACTING_LEVEL)
        steps = plan.steps if plan is not None else []
        ids = "".join(
            f"\n- `{seeded_task_id(index)}`: {step}" for index, step in enumerate(steps, start=1)
        )
        return (
            f"The operator approved this plan. The conversation is now at the {level} "
            + "level and its task list holds your steps. Carry the plan out now, marking "
            + "each task in_progress as you start it and completed as you finish it."
            + (f" The tasks' ids:{ids}" if ids else "")
        )

    return toolset
