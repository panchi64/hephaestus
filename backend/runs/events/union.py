"""The assembled event union and the stamped :class:`Event` envelope."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from pydantic import Field

from .approvals import (
    ApprovalDecided,
    ApprovalRequired,
    QuestionAnswered,
    QuestionAsked,
)
from .browser import BrowserOpened
from .citations import CitationAdded
from .context import ContextInjected
from .conversation import (
    CompactionDelta,
    CompactionFailed,
    CompactionStarted,
    ConversationCompacted,
    ConversationTitled,
)
from .lifecycle import (
    AnswerDelta,
    AnswerRetracted,
    LimitNotice,
    RunDequeued,
    RunEnded,
    RunError,
    RunQueued,
    RunStarted,
    StepCompleted,
    StepStarted,
    ThinkingDelta,
)
from .messages import (
    InboxWaiting,
    MessageEdited,
    MessageHeld,
    MessageInjected,
    MessageQueued,
    MessageWithdrawn,
)
from .metrics import RunMetrics
from .plan import PermissionChanged, PlanUpdated, TasksUpdated
from .plugins import PluginWindowOpened
from .spans import SpanCompleted
from .tools import ToolCompleted, ToolFailed, ToolPreparing, ToolStarted
from .view import ViewLive, ViewLiveStopped, ViewSnapshot

# Nothing here reports a sub-agent's progress: it is a run with a stream of its own, and a
# copy relayed onto its parent's would stop when the parent's turn ends.
EventBody = Annotated[
    RunStarted
    | RunQueued
    | RunDequeued
    | RunMetrics
    | RunEnded
    | RunError
    | StepStarted
    | StepCompleted
    | ThinkingDelta
    | AnswerDelta
    | AnswerRetracted
    | ToolPreparing
    | ToolStarted
    | ToolCompleted
    | ToolFailed
    | SpanCompleted
    | CitationAdded
    | BrowserOpened
    | PluginWindowOpened
    | ViewLive
    | ViewLiveStopped
    | ViewSnapshot
    | ConversationTitled
    | CompactionStarted
    | CompactionDelta
    | CompactionFailed
    | ConversationCompacted
    | ContextInjected
    | ApprovalRequired
    | ApprovalDecided
    | QuestionAsked
    | QuestionAnswered
    | MessageQueued
    | MessageEdited
    | MessageWithdrawn
    | MessageHeld
    | MessageInjected
    | InboxWaiting
    | TasksUpdated
    | PlanUpdated
    | PermissionChanged
    | LimitNotice,
    Field(discriminator="type"),
]


@dataclass(frozen=True, slots=True)
class Event:
    """A stamped event: the producer's body plus the run-assigned seq/ts."""

    seq: int
    ts: datetime
    body: EventBody

    def envelope(self) -> dict[str, object]:
        """Flat ``{type, seq, ts, ...payload}`` dict — the on-the-wire shape."""
        data: dict[str, object] = self.body.model_dump(mode="json")
        data["seq"] = self.seq
        data["ts"] = self.ts.isoformat()
        return data

    def sse(self) -> str:
        """One SSE frame: ``id:`` carries seq for Last-Event-ID resume."""
        payload = json.dumps(self.envelope(), separators=(",", ":"))
        return f"id: {self.seq}\ndata: {payload}\n\n"
