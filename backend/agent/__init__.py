"""The agent engine: Pydantic AI's ``Agent`` driven through ``agent.iter()``, its node
stream translated into run events, with the deliverable verifier, the loop breaker,
compaction and model fallback around it. ``RunDeps`` carries per-run policy and capability
handles to the tools. See docs/architecture/README.md (Pillar III).
"""

from __future__ import annotations

from tools import RunDeps

from .engine import build_chat_orchestrator, build_resume_orchestrator
from .parking import AwaitingKind, ParkedTurn, awaiting_kind
from .translate import stream_agent_run

__all__ = [
    "RunDeps",
    "AwaitingKind",
    "ParkedTurn",
    "awaiting_kind",
    "build_chat_orchestrator",
    "build_resume_orchestrator",
    "stream_agent_run",
]
