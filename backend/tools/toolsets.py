"""The toolset access-policy stack over Pydantic AI primitives.

Each category toolset is namespaced to ``category_tool`` names, combined, then passed
through the **enabled gate** so an operator-disabled tool is never offered. There is no
relevance pre-filter: a category a manifest declares dormant is offered with its schemas
withheld until the model asks for the group by name (``tool_search.py``).

This module owns only the **core** categories (asking, files, shell, tasks and plan, wired
by ``app.py``). Every feature category arrives from its manifest's ``toolsets``
export and is folded in at app assembly.

Asking is not a filter: those tools pause for operator approval at execution time. The
**approval gate** marks every tool the level asks about (an exit at Auto) as needing
approval, so the call returns to the engine undone. A tool's own marking is left alone; the
gate only adds (``services/permissions``).

Last is the **describing stage** (``describe.py``), which owns no policy: it rewrites each
definition's model-facing text into the namespaced names and drops library scaffolding.
It runs after the gates so a description cannot decide whether a tool is offered. It also
offers every tool a ``narration`` argument (the model's reason for a call, shown in the
work log), which ``tools/narration.py`` strips before validation.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from dataclasses import replace
from typing import cast

from pydantic_ai import AbstractToolset, CombinedToolset, RunContext, ToolDefinition

from core.bounded import BoundedDict
from services.exits import declared_reach
from services.permissions import asks
from services.tool_policy import permission_disabled_tools

from .ask import ask_toolset
from .deps import RunDeps
from .describe import (
    NARRATION_ARG,
    NARRATION_PROPERTY,
    add_property,
    category_names,
    describe,
)
from .files import GATED_TOOLS as _FILES_GATED
from .files import files_toolset
from .harness_events import OwnHarnessEvents
from .offered import is_offered
from .plan import GATED_TOOLS as _PLAN_GATED
from .plan import plan_toolset
from .recover import RecoveringToolset, TolerantTools
from .shell import shell_toolset
from .standing_files import StandingWatch
from .tasks import tasks_toolset

#: Names of core tools that raise `ApprovalRequired` from inside the call, which inspection
#: cannot discover. Core categories have no manifest, so they are seeded into
#: `app.state.gated_tools` at assembly; a name missing there cannot be granted.
CORE_GATED_TOOLS: frozenset[str] = _PLAN_GATED | _FILES_GATED


def _enabled_gate(
    ctx: RunContext[RunDeps], tool_defs: list[ToolDefinition]
) -> list[ToolDefinition]:
    """Withheld tools are not offered to or invoked by the agent (``offered.py``).

    The level can move inside a turn (``tools/plan.py``), so its set is read per request.
    """
    level_withheld = permission_disabled_tools(ctx.deps.permission)
    return [t for t in tool_defs if is_offered(t.name, ctx.deps, level_withheld)]


def _approval_gate(
    ctx: RunContext[RunDeps], tool_defs: list[ToolDefinition]
) -> list[ToolDefinition]:
    """Mark every tool this run's level asks about as needing approval.

    Pydantic AI defers a call to an ``unapproved`` tool, as it does for
    ``requires_approval=True``, so the engine rules on the call and its arguments before
    anything happens (``services/permissions/decide.py``). The definition is rewritten, not
    filtered out: a gated tool says it needs permission, a withheld one that it doesn't
    exist.

    Only ``function`` tools are touched. An ``output`` tool ends the run and an ``external``
    one is already deferred; marking either would change what the deferral means.
    """
    return [
        replace(tool_def, kind="unapproved")
        if tool_def.kind == "function"
        and asks(ctx.deps.permission, tool_def.name, declared=declared_reach(tool_def.metadata))
        else tool_def
        for tool_def in tool_defs
    ]


def _narrated(tool_def: ToolDefinition) -> ToolDefinition:
    """Offer this tool a ``narration`` argument, reads included: a name and arguments say
    what a call does, never why, and the work log leads with the latest reason. The
    property is charged on every request (``tests/test_tool_schema_cost.py``).

    Unconditional, so there is no second sensitivity list to rot beside the catalog.

    **Except a tool that already declares its own ``narration``** (an MCP server's or an
    integration's). Overwriting it would give the model our description for their argument
    and the strip would take the value from a tool that needed it; ``tools/narration.py``
    recognises ours by its exact subschema. The property comes off before validation.
    """
    if NARRATION_ARG in (tool_def.parameters_json_schema.get("properties") or {}):
        return tool_def
    return replace(
        tool_def,
        parameters_json_schema=add_property(
            tool_def.parameters_json_schema, NARRATION_ARG, NARRATION_PROPERTY
        ),
    )


# A description and schema, kept serialized so each hit is a copy the caller owns.
_MAX_RESTATED = 1024
_restated: BoundedDict[
    tuple[tuple[tuple[str, frozenset[str]], ...], str, str | None, str], tuple[str | None, str]
] = BoundedDict(_MAX_RESTATED, refresh_on_read=True)


def _restate(
    tool_def: ToolDefinition,
    names: Mapping[str, frozenset[str]],
    catalog: tuple[tuple[str, frozenset[str]], ...],
) -> ToolDefinition:
    """``tool_def`` described and narrated, rewritten once per distinct input.

    The rewrite reads only the name, description, schema and ``catalog`` (``names`` as a
    key). Every other field comes from ``tool_def``, so gating is never cached.
    """
    key = (
        catalog,
        tool_def.name,
        tool_def.description,
        json.dumps(tool_def.parameters_json_schema),
    )
    entry = _restated.get(key)
    if entry is None:
        made = _narrated(describe(tool_def, names))
        entry = _restated[key] = (made.description, json.dumps(made.parameters_json_schema))
    description, schema = entry
    return replace(
        tool_def,
        description=description,
        parameters_json_schema=cast(dict[str, object], json.loads(schema)),
    )


def core_categories() -> dict[str, AbstractToolset[RunDeps]]:
    """The categories the harness itself contributes; everything else is a manifest's."""
    return {
        "ask": ask_toolset(),
        "files": files_toolset(),
        # `tasks` is the checklist kept at every level, `plan` the document a Plan-level
        # turn submits for approval.
        "tasks": tasks_toolset(),
        "plan": plan_toolset(),
        "shell": shell_toolset(),
    }


def build_agent_toolsets(
    categories: Mapping[str, AbstractToolset[RunDeps]] | None = None,
    dormant: Collection[str] = (),
    *,
    call_timeout_s: float | None = None,
) -> list[AbstractToolset[RunDeps]]:
    """Compose the gated, namespaced toolset stack handed to the Agent.

    ``categories`` is the assembled mapping (core + every manifest's export); ``None`` (a
    stateless/test turn) composes the core categories only. ``dormant`` names categories
    whose schemas are withheld until revealed (``tool_search.py``); an unknown name is
    ignored, since a category can be absent for reasons this layer cannot see.

    **Deferral is marked innermost, before every gate.** The enabled filter runs outside
    it, so a switched-off tool never enters the search corpus and cannot be revealed by
    naming its group; the approval gate and describing pass also run outside it, so a
    revealed tool carries the same ``unapproved`` kind and description it would have had
    undeferred. ``call_timeout_s`` bounds each call (``recover.py``).
    """
    cats = dict(categories) if categories is not None else core_categories()
    deferred = frozenset(dormant)
    prefixed = [
        TolerantTools(toolset, category=name).prefixed(name).defer_loading()
        if name in deferred
        else TolerantTools(toolset, category=name).prefixed(name)
        for name, toolset in cats.items()
    ]
    combined = CombinedToolset(prefixed)
    names = category_names(cats)
    catalog = tuple(sorted(names.items()))

    def _describe(
        _ctx: RunContext[RunDeps], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        """Restate each tool in this catalog's names and offer it a place to say why.

        Narration is added after the rewrite because its text is written against the
        namespaced catalog.
        """
        return [_restate(tool_def, names, catalog) for tool_def in tool_defs]

    # Namespaced, filtered, gated, then described: the gate classifies by the prefixed name,
    # and the rewrite resolves cross-references against those names (`describe.py`).
    # Every tool is stamped with the harness events owner, since a per-category list would
    # rot (`tools/harness_events.py`). Recovery wraps all of it, so a call that raises is
    # reported to the model from any layer.
    stack = combined.prepared(_enabled_gate).prepared(_approval_gate).prepared(_describe)
    return [
        RecoveringToolset(StandingWatch(OwnHarnessEvents(stack)), call_timeout_s=call_timeout_s)
    ]
