"""The `settings` category: the agent reading and changing platform settings for the
operator. Every change goes through approval, as one card per batch."""

from __future__ import annotations

from pydantic import JsonValue
from pydantic_ai import AbstractToolset, FunctionToolset, ModelRetry, RunContext

from core.diagnostics import render_tool_error
from core.exceptions import InvalidInputError
from services.platform_settings import PlatformSettings, SettingChange

from .deps import RunDeps
from .failures import unavailable

_UNAVAILABLE = "platform settings are unavailable in this deployment"


def settings_toolset() -> AbstractToolset[RunDeps]:
    toolset = FunctionToolset[RunDeps]()

    @toolset.tool
    async def read(ctx: RunContext[RunDeps]) -> dict[str, JsonValue]:
        """The platform's settings as they stand: the model bound to each role
        (`models`), the endpoints a role can bind (`endpoints`), the chat preferences
        (`chat`) and which platform skills are on (`skills`). Read this before
        `settings_change`, to name real endpoint ids and preferences."""
        platform = ctx.deps.caps.get_optional(PlatformSettings)
        if platform is None:
            raise unavailable(_UNAVAILABLE)
        return await platform.read(ctx.deps.owner_id)

    @toolset.tool(requires_approval=True)
    async def change(ctx: RunContext[RunDeps], changes: list[SettingChange]) -> str:
        """Change platform settings when the operator asks for it, all in one call; the
        operator approves the whole batch at once. Each change is a `key` and a `value`:

        - `model.<role>` (`main`, `utility`, `subagent`, `embedding`):
          `{"endpoint_ids": [...], "model": "<model or null>"}`, the head endpoint first.
        - `chat.<preference>`: the new value, for a key `settings_read` lists under `chat`.
        - `skill.<name>`: `true` to turn a platform skill on, `false` to turn it off.

        Every change is checked before any is written, and a batch holding a bad change is
        refused whole."""
        platform = ctx.deps.caps.get_optional(PlatformSettings)
        if platform is None:
            raise unavailable(_UNAVAILABLE)
        try:
            written = await platform.apply(ctx.deps.owner_id, changes)
        except InvalidInputError as exc:
            raise ModelRetry(
                render_tool_error(
                    str(exc),
                    hints=["call settings_read for the keys, roles and endpoint ids that exist"],
                )
            ) from exc
        return "Changed " + ", ".join(written) + "."

    return toolset
