"""The platform settings the agent may read and change for the operator.

The catalog is deliberately small: the model each role runs on, the chat preferences and
which platform skills are on. Secrets, the vault, tool toggles and permission levels are
not in it. A batch of changes is validated in full before any is written, so a bad entry
leaves everything as it was. The writes themselves span several stores and are not one
transaction.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from core.exceptions import InvalidInputError, NotFoundError
from services import llm
from services.chat_preferences import (
    ChatSettings,
    apply_chat_settings,
    check_chat_settings,
    current_chat_settings,
)
from services.registry import ModelRegistry
from services.reindex import EmbeddingReindexer
from services.settings_store import SettingsStore
from services.skills.platform import PlatformSkills

MODEL_PREFIX = "model."
CHAT_PREFIX = "chat."
SKILL_PREFIX = "skill."
# The one preference where null is a value (no cap); elsewhere it means "unchanged".
NULLABLE_CHAT = frozenset({"subagent_max_concurrent"})


class SettingChange(BaseModel):
    """One change: ``model.<role>``, ``chat.<preference>`` or ``skill.<name>``."""

    key: str
    value: JsonValue


class RoleBinding(BaseModel):
    """What a ``model.<role>`` change binds: an endpoint chain, head first, and an
    optional model pinned on the head (None for the endpoint's default)."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    endpoint_ids: list[str]
    model: str | None = None


async def bind_role(
    models: ModelRegistry,
    reindexer: EmbeddingReindexer | None,
    owner_id: str,
    role: str,
    binding: RoleBinding,
) -> None:
    """Write a binding ``ModelRegistry.check_role`` passed; a changed embedding binding
    re-embeds what the old model indexed, since vectors are segregated by model."""
    prev = await models.get_role_binding(owner_id, role) if role == "embedding" else None
    await models.write_role(owner_id, role, binding.endpoint_ids, model=binding.model)
    if reindexer is not None and prev is not None and prev != (binding.endpoint_ids, binding.model):
        reindexer.trigger(owner_id)


class PlatformSettings:
    def __init__(
        self,
        models: ModelRegistry,
        settings: SettingsStore,
        skills: PlatformSkills,
        reindexer: EmbeddingReindexer | None = None,
    ) -> None:
        self._models: ModelRegistry = models
        self._settings: SettingsStore = settings
        self._skills: PlatformSkills = skills
        self._reindexer: EmbeddingReindexer | None = reindexer

    async def read(self, owner_id: str) -> dict[str, JsonValue]:
        """Every setting in the catalog as it stands, and the endpoints a role may bind."""
        roles: dict[str, JsonValue] = {}
        for role in sorted(llm.ROLES):
            endpoint_ids, model = await self._models.get_role_binding(owner_id, role)
            roles[role] = {"endpoint_ids": list(endpoint_ids), "model": model}
        endpoints: list[JsonValue] = [
            {
                "id": e.id,
                "name": e.name,
                "provider": e.provider,
                "default_model": e.model,
                "native_tools": e.native_tools,
                "vision": e.vision,
                "enabled": e.enabled,
            }
            for e in await self._models.list_endpoints(owner_id)
        ]
        chat = await current_chat_settings(self._settings, owner_id)
        off = await self._skills.disabled(owner_id)
        skills: dict[str, JsonValue] = {
            entry.skill.name: entry.skill.name not in off for entry in self._skills.all()
        }
        return {
            "models": roles,
            "endpoints": endpoints,
            "chat": chat.model_dump(mode="json"),
            "skills": skills,
        }

    async def apply(self, owner_id: str, changes: Sequence[SettingChange]) -> list[str]:
        """Validate every change, then write them all. Returns the keys written.

        Raises ``InvalidInputError`` naming the first bad change, having written nothing."""
        if not changes:
            raise InvalidInputError("no changes were given")
        roles: dict[str, RoleBinding] = {}
        chat: dict[str, JsonValue] = {}
        skills: dict[str, bool] = {}
        known_skills = {entry.skill.name for entry in self._skills.all()}
        for change in changes:
            key = change.key
            if key.startswith(MODEL_PREFIX):
                role = key.removeprefix(MODEL_PREFIX)
                try:
                    binding = RoleBinding.model_validate(change.value)
                except ValidationError as exc:
                    raise InvalidInputError(f"{key}: {_first_error(exc)}") from exc
                try:
                    await self._models.check_role(
                        owner_id, role, binding.endpoint_ids, model=binding.model
                    )
                except (ValueError, NotFoundError) as exc:
                    raise InvalidInputError(f"{key}: {exc}") from exc
                roles[role] = binding
            elif key.startswith(CHAT_PREFIX):
                field = key.removeprefix(CHAT_PREFIX)
                if field not in ChatSettings.model_fields:
                    raise InvalidInputError(f"{key}: no such chat preference")
                if change.value is None and field not in NULLABLE_CHAT:
                    raise InvalidInputError(f"{key}: needs a value; null leaves it unchanged")
                chat[field] = change.value
            elif key.startswith(SKILL_PREFIX):
                name = key.removeprefix(SKILL_PREFIX)
                if name not in known_skills:
                    raise InvalidInputError(f"{key}: no platform skill by that name")
                if not isinstance(change.value, bool):
                    raise InvalidInputError(f"{key}: the value is true (on) or false (off)")
                skills[name] = change.value
            else:
                raise InvalidInputError(
                    f"{key}: not a setting; keys start with model., chat. or skill."
                )
        try:
            chat_body = ChatSettings.model_validate(chat)
        except ValidationError as exc:
            raise InvalidInputError(f"{CHAT_PREFIX}{_first_error(exc)}") from exc
        chat_update = await check_chat_settings(self._settings, owner_id, chat_body)

        for role, binding in roles.items():
            await bind_role(self._models, self._reindexer, owner_id, role, binding)
        if chat:
            _ = await apply_chat_settings(self._settings, owner_id, chat_update)
        for name, enabled in skills.items():
            await self._skills.set_enabled(owner_id, name, enabled)
        return [change.key for change in changes]


def _first_error(exc: ValidationError) -> str:
    """The first error, led by the field path pydantic located it at."""
    error = exc.errors()[0]
    where = ".".join(str(part) for part in error["loc"])
    return f"{where}: {error['msg']}" if where else error["msg"]
