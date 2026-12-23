"""The thread's working state, which history records as changes: the task list and the
session folder's files (`pydantic_ai.messages.StatePart`).

The library states a key again in full after a fold drops it from history.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import override

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import Authority, ModelMessage, StatePart
from pydantic_ai.models import ModelRequestContext

from core.parts import summary_of, unforgeable
from tools.deps import PromptContextProvider, PromptContextRequest, RunDeps
from tools.tasks import tasks_context
from tools.workspace_context import workspace_context

from .emit import ChassisEvent, is_side_run
from .injections import contributor_id, injection_body, new_to_thread

_PROVIDERS: Mapping[str, PromptContextProvider] = {
    "tasks": tasks_context,
    "session-files": workspace_context,
}


@dataclass
class _Read:
    """What one turn's providers returned, by state key."""

    at: tuple[str, str]
    blocks: dict[str, str]
    announced: bool = False


@dataclass
class TurnState(AbstractCapability[RunDeps]):
    """State the task list and session files, read once per turn rather than per request."""

    id: str | None = "turn_state"
    #: Agents write both, so neither is ever stated in the application's voice.
    authority: Authority = "none"
    _read: _Read | None = field(default=None, init=False, repr=False)

    @override
    async def get_state(self, ctx: RunContext[RunDeps]) -> Mapping[str, StatePart]:
        # A fold mid-turn restates the value, so it is read again for the new summary.
        at = (ctx.deps.run.id, _latest_summary(ctx.messages))
        if self._read is None or self._read.at != at:
            self._read = _Read(at, await _blocks(ctx.deps))
        # `split_recorded_opening` stores a request from its prompt on, so state goes after it.
        # The library's own withdrawal would copy the placement of the part it withdraws.
        return {
            key: StatePart(content=unforgeable(text), withdrawn=not text, placement="append")
            for key, text in self._read.blocks.items()
        }

    @override
    async def before_model_request(
        self, ctx: RunContext[RunDeps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        read = self._read
        if read is None or read.announced or is_side_run(ctx.metadata):
            return request_context
        read.announced = True
        for key, text in read.blocks.items():
            if not text:
                continue
            body = injection_body(contributor_id(_PROVIDERS[key]), text, "prompt")
            if new_to_thread(ctx.deps.conversation_id, body):
                _ = await ctx.emit(ChassisEvent(body=body))
        return request_context


async def _blocks(deps: RunDeps) -> dict[str, str]:
    """Each provider's block, empty when it has nothing to say, which withdraws its key."""
    request = PromptContextRequest(
        caps=deps.caps,
        owner_id=deps.owner_id,
        conversation_id=deps.conversation_id,
        project_id=deps.project_id,
        worktree=deps.worktree,
        workspace_key=deps.workspace_key,
    )
    return {key: await provider(request) for key, provider in _PROVIDERS.items()}


def _latest_summary(messages: list[ModelMessage]) -> str:
    """The text of the last fold's summary in ``messages``, or ``""``."""
    found = next((part for m in reversed(messages) if (part := summary_of(m))), None)
    return (found.content or "") if found else ""
