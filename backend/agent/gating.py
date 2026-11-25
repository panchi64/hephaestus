"""Ruling on the calls a turn deferred: the engine's half of the decision.

A turn wanting a call the level asks about, or one a tool stopped itself for, ends with the
call unexecuted; :func:`settle_deferred` walks the batch and returns the calls settled
without a human and those needing one, so ``turn.py`` keeps control flow, not policy.
``services/permissions`` owns the rule and ``services/approval_grants`` what a standing
grant covers.
"""

from __future__ import annotations

from collections.abc import MutableMapping, Sequence
from dataclasses import dataclass

from pydantic_ai import ToolApproved, ToolDenied
from pydantic_ai.messages import ToolCallPart

from core.container import ServiceContainer
from runs import Run
from services.approval_grants import ApprovalGrantStore, GrantInfo, covered_by_grant
from services.permissions import AUTO_KEY, Decision, ask_reason, blocked_message, decide


@dataclass(kw_only=True)
class GrantApproved(ToolApproved):
    """An approval a standing conversation grant produced, marked as one.

    The approve route re-validates what a parked turn settled without the operator, since a
    grant can be revoked or lapse while the run waits. The mark rides on the decision
    because that is the only part of the settled pile that crosses into the parked payload.
    """


async def settle_deferred(
    run: Run,
    approvals: Sequence[ToolCallPart],
    *,
    caps: ServiceContainer,
    conversation_id: str | None,
    permission: str,
    metadata: MutableMapping[str, dict[str, object]] | None = None,
) -> tuple[dict[str, ToolApproved | ToolDenied], list[ToolCallPart]]:
    """Rule on every call this hop deferred, returning ``(settled, manual)``.

    ``settled`` holds the decisions the turn continues on at once: an allow the model never
    notices, or a refusal it is told in place of the result. ``manual`` is what is left for
    the operator; a non-empty one parks the turn. ``metadata`` is the deferral's own, by
    call id; why each asked call asks is written into it, so the park announces it.

    A call the level would ask about runs when a standing grant covers it; grants are
    conversation-scoped, so a stateless turn always asks. A once-only call and a plan
    approval are never covered.
    """
    granted: list[GrantInfo] = []
    store = caps.get_optional(ApprovalGrantStore)
    if store is not None and conversation_id is not None:
        granted = await store.list(run.owner_id, conversation_id)
    settled: dict[str, ToolApproved | ToolDenied] = {}
    manual: list[ToolCallPart] = []
    for call in approvals:
        marked = metadata.get(call.tool_call_id) if metadata is not None else None
        match decide(permission, call.tool_name, marked):
            case Decision.ALLOW:
                settled[call.tool_call_id] = ToolApproved()
            case Decision.BLOCK:
                settled[call.tool_call_id] = ToolDenied(
                    message=blocked_message(permission, call.tool_name)
                )
            case Decision.ASK if covered_by_grant(call.tool_name, marked, granted):
                settled[call.tool_call_id] = GrantApproved()
            case Decision.ASK:
                reason = ask_reason(permission, call.tool_name, marked)
                if reason is not None and metadata is not None:
                    metadata.setdefault(call.tool_call_id, {})[AUTO_KEY] = reason
                manual.append(call)
    return settled, manual
