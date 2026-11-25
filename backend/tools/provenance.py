"""The check `web_fetch` and `browse_navigate` run before opening an address.

An address the conversation has not seen (``services/webfetch/provenance.py``) defers the
call as a guarded one, so the operator answers it whatever the level below Yolo, and no
standing grant or Auto rule can. Their yes re-enters the call approved, and covers the
host from then on.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai import ApprovalRequired, RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)

from core.workspace_envelope import read_envelope
from services.egress import EgressPolicy
from services.exits import ONCE_KEY
from services.webfetch.provenance import UrlProvenance

from .deps import RunDeps

#: The results whose addresses count as seen: what a search returned and what a page the
#: agent read showed. A result the model's own input shapes (a shell command's output, a
#: file, a script run on a page, the page's network log, `browse_wait_for` repeating the
#: text it waited for) is excluded, since echoing a composed address through one would
#: launder it.
SOURCE_TOOLS = frozenset(
    {
        "web_search",
        "web_fetch",
        "browse_navigate",
        "browse_snapshot",
        "browse_get_text",
        "browse_go_back",
        "browse_go_forward",
        "browse_tabs",
    }
)
#: The source tools whose `url` argument is the page a relative link resolves against.
_PAGE_TOOLS = frozenset({"web_fetch", "browse_navigate"})


def observe_results(store: UrlProvenance, key: str, messages: Sequence[ModelMessage]) -> None:
    """Record every address the conversation's source tools have returned so far."""
    pages: dict[str, str] = {}
    for message in messages:
        if isinstance(message, ModelResponse):
            for part in message.parts:
                if isinstance(part, ToolCallPart) and part.tool_name in _PAGE_TOOLS:
                    url = part.args_as_dict().get("url")
                    if isinstance(url, str):
                        pages[part.tool_call_id] = url
        else:
            for part in message.parts:
                if isinstance(part, ToolReturnPart) and part.tool_name in SOURCE_TOOLS:
                    base = pages.get(part.tool_call_id)
                    store.observe(key, part.model_response_str(), base=base)


def observe_operator(deps: RunDeps, words: str | Sequence[object]) -> None:
    """Record the addresses in a message the operator wrote. A spawned agent's opening
    prompt is its parent's brief, not the operator's, so it records nothing; nor does text
    in a workspace envelope, as a plugin's post was queued before it had a sender."""
    store = deps.caps.get_optional(UrlProvenance)
    if store is None or deps.reports_to_parent:
        return
    for text in [words] if isinstance(words, str) else words:
        if isinstance(text, str) and read_envelope(text) is None:
            store.observe(deps.scratch_key, text)


async def require_seen(ctx: RunContext[RunDeps], url: str) -> None:
    """Defer the call for the operator unless ``url`` is one the conversation has seen.

    Raises:
        ApprovalRequired: the address is unseen and nobody has approved this call yet.
    """
    deps = ctx.deps
    store = deps.caps.get_optional(UrlProvenance)
    if store is None or deps.permission == "full":
        return
    key = deps.scratch_key
    if ctx.tool_call_approved:
        store.grant(key, url)
        return
    observe_results(store, key, ctx.messages)
    policy = deps.caps.get_optional(EgressPolicy)
    allowlist = await policy.allowed_for(key) if policy is not None else frozenset[str]()
    reason = store.unseen_reason(key, url, allowlist)
    if reason is not None:
        raise ApprovalRequired(metadata={ONCE_KEY: reason})
