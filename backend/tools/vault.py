"""Password-vault tools (`VAULT-2`) — the agent's read access to the operator's secrets.

See ``plugins/mail/tools.py`` for why the category is registered before it exists.

The agent reading the operator's secrets manager is an explicitly sensitive action, so
**every** tool here carries ``requires_approval=True``. The marking is static rather than
conditional on purpose: there is no shape of vault read that is routine enough to be waved
through, and a condition is one more thing that can be wrong. Each call takes a
plain-language ``reason`` that rides onto the approval prompt, so the operator judges *why*
a credential is wanted without reconstructing it from the conversation.

Thin, like every tool: the lock, the key, and the sealing live in ``services/secret_vault``.
A locked vault is a failure the model can act on (ask the operator to unlock), not a retry
— the model retrying cannot open a lock only the operator can.
"""

from __future__ import annotations

from pydantic_ai import FunctionToolset, ModelRetry, RunContext, ToolFailed

from core.diagnostics import UNAVAILABLE_CODE, render_tool_error
from core.exceptions import NotFoundError
from services.secret_vault import SecretEntryView, SecretVaultLocked, SecretVaultService

from .deps import RunDeps
from .failures import unavailable

_UNAVAILABLE = "the password vault is unavailable in this session"

# Module-level so the prompt corpus (`devkit/prompts.py`) audits its wording.
_LOCKED = render_tool_error(
    "the password vault is locked",
    hints=["only the operator can unlock it; ask them to open it"],
    code=UNAVAILABLE_CODE,
)


def _summary(view: SecretEntryView) -> dict[str, object]:
    """An entry without its secret — enough to say what is stored and pick one."""
    return {"id": view.id, "name": view.name, "username": view.username, "url": view.url}


def vault_toolset() -> FunctionToolset[RunDeps]:
    toolset: FunctionToolset[RunDeps] = FunctionToolset()

    @toolset.tool(requires_approval=True)
    async def get(
        ctx: RunContext[RunDeps], reason: str, entry_id: str | None = None
    ) -> dict[str, object]:
        """Returns one vault entry, its password included, by `entry_id`, or lists the
        entries without passwords (`id`, `name`, `username`, `url`) when no `entry_id` is
        given. Stops for the operator's approval.

        Use a secret only where the task needs it, such as signing in or configuring a
        service, never in a reply or a file. When the vault is locked, the call fails;
        only the operator can unlock it, so ask them rather than retrying.

        Args:
            reason: Which credential you need, what you will do with it, and where.
            entry_id: The entry's `id`, from a listing.
        """
        del reason  # Read by the approval card from the call's arguments, not by this body.
        service = ctx.deps.caps.get_optional(SecretVaultService)
        if service is None:
            raise unavailable(_UNAVAILABLE, hints=["tell the operator the vault is out of reach"])
        if entry_id is None:
            try:
                views = await service.list_entries(ctx.deps.owner_id)
            except SecretVaultLocked as exc:
                raise ToolFailed(_LOCKED) from exc
            return {"entries": [_summary(v) for v in views]}
        try:
            view = await service.get(ctx.deps.owner_id, entry_id)
        except SecretVaultLocked as exc:
            raise ToolFailed(_LOCKED) from exc
        except NotFoundError as exc:
            raise ModelRetry(
                render_tool_error(
                    f"no vault entry with id {entry_id!r}",
                    hints=["call `vault_get` without `entry_id` for the ids that exist"],
                )
            ) from exc
        return {"entry": {**_summary(view), "password": view.password}}

    return toolset
