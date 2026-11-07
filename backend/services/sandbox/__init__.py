"""Execution-sandbox capability: the value types commands report in, and the staging of
operator files into a workspace. Commands run in each conversation's VM
(:mod:`services.vm`)."""

from __future__ import annotations

from .base import SandboxError, SandboxResult
from .gitenv import git_config_pins
from .staging import (
    STAGE_DIR,
    safe_name,
    stage_attachment,
    stage_unique,
    suffixed,
)

__all__ = [
    "STAGE_DIR",
    "SandboxError",
    "SandboxResult",
    "git_config_pins",
    "safe_name",
    "stage_attachment",
    "stage_unique",
    "suffixed",
]
