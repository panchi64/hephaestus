"""``run_code``: the model writes a script that calls tools, and only what it returns
reaches the context.

Reading twelve files to find three, or searching per list item, pays for every
intermediate result twice (a round trip, then context the model ignores).
``pydantic_ai_harness``'s ``CodeMode`` folds tools into async Python functions inside a
Monty sandbox that runs in this process. Each call a script makes goes through the agent's
own tool stack (``ToolManager.handle_call``), so the enabled gate, approval gate,
describing stage, narration and capability hooks all apply. The sandbox has no filesystem,
network or clock. Unlike the library default, a folded tool also stays a direct call:
``run_code`` is for fan-outs.

Which tools a script may call is the permission level's answer, read live. A tool is folded
only if it is still an ordinary ``function`` after the approval gate in
``tools/toolsets.py`` marked everything the level doesn't clear, so a tool the level would
ask about stays direct and parks as before. ``CodeMode`` re-reads the catalog each step, so
a mid-conversation level change applies at the next. Three tools stay direct at every
level (:data:`NATIVE_ONLY`): asking a question and entering or submitting a plan, which end
or reshape the turn. A tool whose argument is itself a program (``code_arg_name`` metadata,
such as the shell's) stays direct by the library's rule.

What must still be ruled on inside a script is the call that gates itself (a global recall,
an untrusted external tool, a skill edit), which the catalog can't foresee.
:class:`CodeModeCapability` rules inline as a top-level batch gets (``agent/gating.py``: the
level, grants, Auto's review, the turn's boundary and review budget); a call needing the
operator is refused with words telling the model to call it directly, where it can park.
A nested call is recognised by context: the sandbox dispatches through its own
``ToolManager`` whose context is the ``run_code`` call's.

The library streams no event for a script's call, so this capability announces each
(``agent/emit.py``'s ``NestedToolStarted`` / ``NestedToolFinished``) and
``agent/translate.py`` turns them into ordinary ``tool.*`` frames carrying the script's
``parent_tool_call_id``. A reload rebuilds the rows from the record the library writes on
the script's result, to which this module adds each failed call's text
(``services/conversation_view.py``).

A nested call's failure raises inside the script. One the script does not catch fails
``run_code`` with that call's text instead of the library's retry, since no change to the
script's arguments would fix it and a retry spends a budget whose end is the turn's.
"""

from __future__ import annotations

import warnings
from collections.abc import Container
from dataclasses import dataclass, field, replace
from typing import cast, override

from pydantic_ai import (
    AbstractToolset,
    DeferredToolRequests,
    DeferredToolResults,
    RunContext,
    ToolApproved,
    ToolDefinition,
    ToolDenied,
)
from pydantic_ai.capabilities.abstract import (
    RawToolArgs,
    ValidatedToolArgs,
    WrapToolExecuteHandler,
)
from pydantic_ai.exceptions import ApprovalRequired, CallDeferred, ModelRetry, ToolFailed
from pydantic_ai.messages import ToolCallPart, ToolReturn, ToolReturnPart
from pydantic_ai.toolsets.abstract import ToolsetTool
from pydantic_ai_harness.code_mode import CodeMode, CodeModeReturnSchemaWarning, CodeModeToolset
from pydantic_monty import MontyRuntimeError

from core.config import Settings
from core.diagnostics import REFUSED_CODE, render_denial, render_tool_error
from services.exits import CHASSIS_TOOLS, REACH_METADATA_KEY, declared_reach
from services.permissions import asks, withheld
from tools import RunDeps
from tools.code_mode_marks import RUN_CODE, script_call_of
from tools.describe import NARRATION_ARG, NARRATION_PROPERTY, add_property, drop_properties
from tools.failures import invalid_arguments
from tools.fenced import fenced_result
from tools.recover import describe_failure
from tools.report import REPORT_TOOL, beside_a_report, report_filed
from tools.spill import holds_untrusted, spill_large

from .emit import NestedToolFinished, NestedToolStarted
from .gating import settle_deferred

#: Tools that stay direct at every level. Each ends or reshapes the turn (a question
#: suspends it; a plan changes what the thread may do), which a script can neither wait for
#: nor survive.
NATIVE_ONLY: frozenset[str] = frozenset({"ask_user_question", "plan_enter", "plan_submit"})

#: Appended under the signatures, which are bare (``_NarratedCodeModeToolset``).
_CATALOG_NOTE = (
    "\n\nEach function is the tool of the same name, offered to you directly as well; its "
    "description there says what it does. Call a tool directly for one lookup, and write "
    "a script when many calls feed one answer and only the answer needs to come back. "
    "A tool that fails raises an exception inside the script; catch it with try/except to "
    "keep the script's other results."
)

#: Added to a nested failure the script let escape, which is what ``run_code`` fails with.
UNCAUGHT_NOTE = (
    "the script stopped at this failure because it did not catch it, so its other results "
    "were not returned; catch a tool's failure with try/except to keep them"
)

#: How the library marks what a script printed before it failed, ahead of the error.
_PRINTED_OPEN = "[stdout before error]\n"
_PRINTED_CLOSE = "\n[/stdout before error]"

#: Where a script's answer came from when a call it made handed it fenced text.
_BUILT_FROM_UNTRUSTED = "run_code, from tool results that were untrusted"

#: What a script that returned and printed nothing reads as.
NOTHING_RETURNED = "The script finished, printing nothing and returning nothing or an empty object."


def _said_something(result: object) -> object:
    """``result``, unless the script left nothing, which the harness returns as ``{}``: a
    model reads an empty object as tools that found nothing."""
    if not isinstance(result, ToolReturn):
        return result
    returned = cast(ToolReturn[object], result)
    if returned.return_value != {}:
        return returned
    return replace(returned, return_value=NOTHING_RETURNED)


@dataclass(frozen=True, slots=True)
class _NestedFailure:
    """A script's call that failed: its row's text, and what the script saw raised."""

    name: str
    text: str
    raised: str
    #: Raised as ``ToolFailed`` or denied: different arguments would not fix it.
    terminal: bool
    denied: bool = False
    exception: Exception | None = None


@dataclass(slots=True)
class _ScriptRecord:
    """What one ``run_code`` script's calls did, for its result and its failure."""

    finished: list[str] = field(default_factory=list[str])
    failures: dict[str, _NestedFailure] = field(default_factory=dict[str, _NestedFailure])
    #: A call handed the script fenced text, which a script can slice out of its fence.
    untrusted: bool = False


# The harness warns that folded tools have no return schema (`-> Any`); true of most of this
# catalog and not actionable.
warnings.filterwarnings("ignore", category=CodeModeReturnSchemaWarning)


@dataclass(frozen=True, slots=True)
class CodeModeLimits:
    """How far one ``run_code`` script may go. The duration and memory caps are Monty's,
    per snippet; ``max_tool_calls`` is how many tools one script may call."""

    max_duration_s: float = 30.0
    max_memory_bytes: int = 256 * 1024 * 1024
    max_tool_calls: int = 25


def code_mode_limits(settings: Settings) -> CodeModeLimits:
    """The limits a turn's scripts run under, from the turn's one settings object."""
    return CodeModeLimits(
        max_duration_s=settings.code_mode_max_duration_s,
        max_memory_bytes=settings.code_mode_max_memory_mb * 1024 * 1024,
        max_tool_calls=max(1, settings.code_mode_max_tool_calls),
    )


def call_directly_message(tool: str, *, refused: bool = False) -> str:
    """What a script is told when a call it made needs the operator: a denial where it is
    answered as one, ``refused`` where it fails in place."""
    what = f"`{tool}` needs the operator's approval, which a script cannot wait for"
    hints = [f"call `{tool}` directly, outside `run_code`, so it can be approved"]
    if refused:
        return render_tool_error(what, hints=hints, code=REFUSED_CODE)
    return render_denial(what, hints=hints)


def _escaped(raised: ModelRetry | ToolFailed, record: _ScriptRecord) -> _NestedFailure | None:
    """The nested failure a script let escape, if that is what ended it.

    The library fails ``run_code`` with its own ``ToolFailed`` caused by the very exception
    a nested ``ToolFailed`` was. Anything else (a retry, a denial) comes back as a retry
    caused by Monty's error, which keeps only the message, so the latest failure with
    those words is taken: an earlier one the script caught can read the same."""
    cause = raised.__cause__
    if isinstance(raised, ToolFailed):
        return next((f for f in record.failures.values() if f.exception is cause), None)
    if not isinstance(cause, MontyRuntimeError):
        return None
    shown = cause.display(format="msg")
    return next((f for f in reversed(record.failures.values()) if f.raised == shown), None)


def _printed(message: str) -> str:
    """What the script printed before it failed, from the library's error text."""
    _, opened, rest = message.partition(_PRINTED_OPEN)
    return rest.partition(_PRINTED_CLOSE)[0].strip("\n") if opened else ""


def _uncaught_failure(
    raised: ModelRetry | ToolFailed, record: _ScriptRecord
) -> ToolFailed | ModelRetry | None:
    """``run_code``'s failure for a script a nested call's failure ended, else None.

    A terminal one fails ``run_code`` outright. One the model can fix by changing an
    argument stays a retry. Either names the call and the calls that already ran, which
    the library's text leaves out and a retry would run again."""
    failure = _escaped(raised, record)
    if failure is None:
        return None
    ended = "was denied" if failure.denied else "failed"
    lines = [
        failure.text,
        f"  help: {UNCAUGHT_NOTE}",
        f"  note: the call that {ended}: {failure.name}",
    ]
    if record.finished:
        lines.append(f"  note: calls that finished before it: {', '.join(record.finished)}")
    if printed := _printed(raised.message):
        lines.append(printed)
    if not failure.terminal:
        lines.append("  help: the calls that finished have already run; don't repeat them")
        return ModelRetry("\n".join(lines))
    return ToolFailed("\n".join(lines))


def _record_failures(result: object, record: _ScriptRecord) -> None:
    """Add each failed call's text to the script's returns, so a reload shows it as live did."""
    if not record.failures or not isinstance(result, ToolReturn):
        return
    metadata = cast(object, cast(ToolReturn[object], result).metadata)
    if not isinstance(metadata, dict):
        return
    returns = cast(dict[str, object], metadata).get("tool_returns")
    if not isinstance(returns, dict):
        return
    recorded = cast(dict[str, ToolReturnPart], returns)
    for call_id, failure in record.failures.items():
        _ = recorded.setdefault(
            call_id,
            ToolReturnPart(
                tool_name=failure.name,
                content=failure.text,
                tool_call_id=call_id,
                outcome="failed",
            ),
        )


def clears_unasked(_ctx: RunContext[RunDeps], tool_def: ToolDefinition) -> bool:
    """Whether a script may call this tool: still an ordinary function after the approval
    gate marked what the level doesn't clear, and not a must-stay-direct tool. The selector
    ``CodeMode`` applies each step."""
    return tool_def.kind == "function" and tool_def.name not in NATIVE_ONLY


def _error_text(name: str, error: Exception) -> str:
    """The text a failed nested call's row shows."""
    if isinstance(error, ModelRetry | ToolFailed):
        return error.message
    return describe_failure(name, error)


@dataclass
class _NarratedCodeModeToolset(CodeModeToolset[RunDeps]):
    """The harness's toolset, with folded tools kept direct and ``run_code`` stated like every
    other tool.

    Adds to the library's definition the ``narration`` argument (``tools/toolsets._narrated``;
    ``run_code`` is added outside that stage) and its reach (``services/exits.py``).
    """

    @staticmethod
    @override
    def _build_description(
        callable_defs: dict[str, ToolDefinition],
        inline_names: Container[str],
        *,
        has_os: bool,
        has_mount: bool,
        has_clock: bool,
        host_modules: str,
    ) -> str:
        """The library's description, with each function as a bare signature.

        Folded tools are also offered directly with full description and schema, so repeating
        them as docstrings would pay for the catalog twice per request. Only the Python shape
        is rendered (parameters and the return type a script indexes), and the note says
        where the prose is. ``narration`` is omitted: it is the operator's sentence about one
        call, which the script explains itself. (A script passing one isn't refused: the
        type-check stubs keep it and it is stripped before validation.)"""
        compact = {
            name: replace(
                tool_def,
                description=None,
                parameters_json_schema=drop_properties(
                    tool_def.parameters_json_schema, (NARRATION_ARG,)
                ),
            )
            for name, tool_def in callable_defs.items()
        }
        base = CodeModeToolset._build_description(
            compact,
            inline_names,
            has_os=has_os,
            has_mount=has_mount,
            has_clock=has_clock,
            host_modules=host_modules,
        )
        return base + _CATALOG_NOTE if compact else base

    @override
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, object],
        ctx: RunContext[RunDeps],
        tool: ToolsetTool[RunDeps],
    ) -> object:
        """A script's own result is spilled here: it never passes the inner stack's
        recovery layer, which spills every other tool's.

        A script that died of a nested call's terminal failure fails ``run_code`` with that
        failure rather than spending its retry budget on a call no argument could fix."""
        if name != RUN_CODE:
            return cast(object, await super().call_tool(name, tool_args, ctx, tool))
        script = ctx.tool_call_id or ""
        capability = self.capability
        record = (
            capability.open_script(script)
            if isinstance(capability, CodeModeCapability)
            else _ScriptRecord()
        )
        delivered = False
        try:
            result = cast(object, await super().call_tool(name, tool_args, ctx, tool))
            delivered = True
        except (ModelRetry, ToolFailed) as raised:
            failure = _uncaught_failure(raised, record)
            if failure is None:
                raise
            raise failure from raised
        finally:
            if isinstance(capability, CodeModeCapability):
                capability.close_script(script)
            ctx.deps.web_dedupe.settle_script(script, delivered=delivered)
        _record_failures(result, record)
        result = _said_something(result)
        if record.untrusted:
            # The script may have sliced a fenced result out of its fence, so its whole
            # answer is fenced again; the metadata the work log reads stays as it was.
            result = fenced_result(result, _BUILT_FROM_UNTRUSTED)
        return await spill_large(ctx, name, result)

    @override
    async def get_tools(self, ctx: RunContext[RunDeps]) -> dict[str, ToolsetTool[RunDeps]]:
        tools = await super().get_tools(ctx)
        run_code = tools.pop(RUN_CODE, None)
        if run_code is None:
            return tools
        # The library offers a folded tool only inside `run_code`, which would turn every
        # file read and search into a script; one lookup should be one call. So every tool
        # the stack produced is offered again (the library's `search_tools` note kept) and
        # `run_code` joins at the end. Order is folded tools then the rest, each in stack
        # order (the library returns the sets apart, so interleaving is unrecoverable);
        # stable within a level, though a level change moving a tool across the line moves
        # it in the array.
        wrapped: dict[str, ToolsetTool[RunDeps]] = getattr(run_code, "wrapped_tools", {})
        tools = {name: tools.get(name, tool) for name, tool in wrapped.items()} | {
            name: tool for name, tool in tools.items() if name not in wrapped
        }
        tool_def = run_code.tool_def
        tools[RUN_CODE] = replace(
            run_code,
            tool_def=replace(
                tool_def,
                parameters_json_schema=add_property(
                    tool_def.parameters_json_schema, NARRATION_ARG, NARRATION_PROPERTY
                ),
                metadata={
                    **(tool_def.metadata or {}),
                    REACH_METADATA_KEY: CHASSIS_TOOLS[RUN_CODE].value,
                },
            ),
        )
        return tools


@dataclass
class CodeModeCapability(CodeMode[RunDeps]):
    """``CodeMode`` configured for this chassis, plus the rulings and frames nested calls
    need. The script hooks act only on a script's call and pass direct calls through; a
    top-level batch still goes to ``settle_deferred`` and the park. Two hooks rule on every
    call: argument errors are worded, and a call beside or after a report fails."""

    _scripts: dict[str, _ScriptRecord] = field(
        default_factory=dict[str, _ScriptRecord], init=False, repr=False
    )

    def open_script(self, script: str) -> _ScriptRecord:
        """Start recording the calls of the ``run_code`` call ``script``."""
        record = self._scripts[script] = _ScriptRecord()
        return record

    def close_script(self, script: str) -> None:
        _ = self._scripts.pop(script, None)

    @override
    def get_wrapper_toolset(
        self, toolset: AbstractToolset[RunDeps]
    ) -> AbstractToolset[RunDeps] | None:
        # Non-eager tier, no host access, static catalog: `eager` runs a statement before
        # any hook sees the finished call, a mount or OS handler hands the sandbox the host,
        # and a dynamic catalog adds an instruction part that moves with it.
        return _NarratedCodeModeToolset(
            wrapped=toolset,
            tools=self.tools,
            max_retries=self.max_retries,
            max_tool_calls=self.max_tool_calls,
            resource_limits=self.resource_limits,
            capability=self,
        )

    @override
    async def before_tool_validate(
        self,
        ctx: RunContext[RunDeps],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: RawToolArgs,
    ) -> RawToolArgs:
        """Announce a script's call as it begins, skipping an approved call's re-validation."""
        parent = script_call_of(ctx)
        if parent is not None and not ctx.tool_call_approved:
            _ = await ctx.emit(
                NestedToolStarted(
                    parent_tool_call_id=parent,
                    part=call,
                    tool_call_id=call.tool_call_id,
                    tool_name=call.tool_name,
                )
            )
        return args

    @override
    async def after_tool_validate(
        self,
        ctx: RunContext[RunDeps],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: ValidatedToolArgs,
    ) -> ValidatedToolArgs:
        """Fail every call beside or after a report, before an approval could defer it. The
        tools stay offered so the request prefix and the capability catalog, which reads
        them, are the bytes the report's own request carried."""
        if call.tool_name != REPORT_TOOL and (ctx.deps.reported or beside_a_report(ctx)):
            raise report_filed()
        return args

    @override
    async def on_tool_validate_error(
        self,
        ctx: RunContext[RunDeps],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: RawToolArgs,
        error: Exception,
    ) -> ValidatedToolArgs:
        # Every call's validation passes through this capability, which is always on, so it
        # words a schema mismatch for every tool, not only a script's.
        worded = (
            error if isinstance(error, ToolFailed) else invalid_arguments(call.tool_name, error)
        )
        parent = script_call_of(ctx)
        if parent is not None:
            await self._finished(ctx, parent, call, error=worded.message, raised=worded)
        raise worded

    @override
    async def before_tool_execute(
        self,
        ctx: RunContext[RunDeps],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: ValidatedToolArgs,
    ) -> ValidatedToolArgs:
        """Send a script's call the level no longer clears back to be ruled on.

        The catalog was read when the step began; a level that moved since (a plan entered in
        the same batch) would let the script call what is now withheld or asked about.
        Raised as a deferral so the handler below gives the ruling a direct call would get
        under the live level: withheld at Plan, asked about at Auto, refused with the way round
        where only the operator could answer."""
        level, name = ctx.deps.permission, tool_def.name
        declared = declared_reach(tool_def.metadata)
        if (
            script_call_of(ctx) is not None
            and not ctx.tool_call_approved
            and (withheld(level, name, declared=declared) or asks(level, name, declared=declared))
        ):
            raise ApprovalRequired()
        return args

    @override
    async def wrap_tool_execute(
        self,
        ctx: RunContext[RunDeps],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: ValidatedToolArgs,
        handler: WrapToolExecuteHandler,
    ) -> object:
        """Announce how a script's call ended. A deferral is not an ending: the handler rules
        on it and an approved call returns here to run."""
        parent = script_call_of(ctx)
        if parent is None:
            return cast(object, await handler(args))
        try:
            result = cast(object, await handler(args))
        except ApprovalRequired, CallDeferred:
            raise
        except Exception as exc:
            await self._finished(
                ctx, parent, call, error=_error_text(call.tool_name, exc), raised=exc
            )
            raise
        outcome: object = result
        if isinstance(outcome, ToolReturn):
            returned = cast(ToolReturn[object], outcome)
            await self._finished(
                ctx,
                parent,
                call,
                content=returned.return_value,
                user_content=returned.content,
                metadata=cast(object, returned.metadata),
            )
        else:
            await self._finished(ctx, parent, call, content=result)
        return result

    @override
    async def handle_deferred_tool_calls(
        self,
        ctx: RunContext[RunDeps],
        *,
        requests: DeferredToolRequests,
    ) -> DeferredToolResults | None:
        """Rule inline on a script's call that gated itself, as a top-level batch is ruled,
        minus the outcome a script can't take: waiting for the operator.

        The context here is the sandbox manager's, i.e. the ``run_code`` call's, so a nested
        request names that tool; a top-level batch names none and is declined, left to
        ``settle_deferred`` and the park."""
        if ctx.tool_name != RUN_CODE:
            return None
        parent = ctx.tool_call_id or ""
        deps = ctx.deps
        settled: dict[str, ToolApproved | ToolDenied] = {}
        manual: list[ToolCallPart] = []
        if requests.approvals:
            settled, manual = await settle_deferred(
                deps.run,
                requests.approvals,
                caps=deps.caps,
                conversation_id=deps.conversation_id,
                permission=deps.permission,
                metadata=requests.metadata,
            )
        needs_operator = {call.tool_call_id for call in manual}
        approvals: dict[str, ToolApproved | ToolDenied | bool] = {}
        for call in requests.approvals:
            decision = (
                ToolDenied(message=call_directly_message(call.tool_name))
                if call.tool_call_id in needs_operator
                else settled[call.tool_call_id]
            )
            approvals[call.tool_call_id] = decision
            if isinstance(decision, ToolDenied):
                await self._finished(ctx, parent, call, error=decision.message, denied=True)
        # A call that deferred itself for someone else to run — nobody inside a script can.
        calls: dict[str, ToolFailed] = {}
        for call in requests.calls:
            failure = ToolFailed(call_directly_message(call.tool_name, refused=True))
            calls[call.tool_call_id] = failure
            await self._finished(ctx, parent, call, error=failure.message, raised=failure)
        return DeferredToolResults(approvals=approvals, calls=calls)

    async def _finished(
        self,
        ctx: RunContext[RunDeps],
        parent: str,
        call: ToolCallPart,
        *,
        content: object = None,
        user_content: object = None,
        metadata: object = None,
        error: str | None = None,
        raised: Exception | None = None,
        denied: bool = False,
    ) -> None:
        record = self._scripts.get(parent)
        if record is not None and error is None:
            record.finished.append(call.tool_name)
            record.untrusted = record.untrusted or holds_untrusted(content)
        elif record is not None and error is not None:
            # A failure can carry fenced text too (an MCP server's error, a page's), which
            # the script can catch and return.
            record.untrusted = record.untrusted or holds_untrusted(error)
            # A denial reaches the script as the library's own RuntimeError, worded thus.
            shown = f"Tool {call.tool_name!r} call denied: {error}" if denied else None
            record.failures[call.tool_call_id] = _NestedFailure(
                name=call.tool_name,
                text=error,
                raised=shown or (error if raised is None else str(raised)),
                terminal=denied or isinstance(raised, ToolFailed),
                denied=denied,
                exception=raised,
            )
        _ = await ctx.emit(
            NestedToolFinished(
                parent_tool_call_id=parent,
                content=content,
                user_content=user_content,
                metadata=metadata,
                error=error,
                denied=denied,
                tool_call_id=call.tool_call_id,
                tool_name=call.tool_name,
            )
        )


def code_mode_capability(limits: CodeModeLimits | None = None) -> CodeModeCapability:
    """The ``run_code`` capability every agent carries, under ``limits``."""
    limits = limits or CodeModeLimits()
    return CodeModeCapability(
        tools=clears_unasked,
        max_tool_calls=limits.max_tool_calls,
        resource_limits={
            "max_duration_seconds": limits.max_duration_s,
            "max_memory": limits.max_memory_bytes,
        },
    )
