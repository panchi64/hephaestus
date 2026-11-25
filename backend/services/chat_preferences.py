"""The operator's chat preferences as one validated shape, read and merged over the store.

Shared by ``PUT /chat/settings`` and the agent's settings tool, so both take the same
bounds and the same merge rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.exceptions import InvalidInputError
from runs import ContextThresholds
from services.settings_store import (
    WORK_SUMMARY_IDLE_MINUTES_MAX,
    AutoCompactSettings,
    SettingsStore,
    get_auto_compact,
    get_context_thresholds,
    get_first_token_timeout,
    get_inactivity_timeout,
    get_subagent_limit,
    get_work_summary_idle_minutes,
    set_auto_compact,
    set_context_thresholds,
    set_first_token_timeout,
    set_inactivity_timeout,
    set_subagent_limit,
    set_work_summary_idle_minutes,
)


class ChatSettings(BaseModel):
    """Operator-tunable chat preferences. The ``auto_compact*`` fields tune conversation
    compaction, which folds older turns into a summary the thread's own model writes once
    the window fills. Every field is optional on an update (omitted ⇒ unchanged) and
    populated on a read; bounds reject nonsensical values.

    On an update, ``null`` is a value (not an omission) for ``subagent_max_concurrent``, so
    :func:`apply_chat_settings` reads ``model_fields_set`` for it. On a read, ``null`` is
    also meaningful for an ``inactivity_timeout_s`` a deploy disabled."""

    # Forbid extras so a typo'd key is a 422, not a 200 that changed nothing.
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    # A fraction, the same 0–1 quantity the context meter reports. Above 0 (0 would fire on
    # an empty thread) and at most 1 (above it, compaction never fires).
    auto_compact_enabled: bool | None = None
    auto_compact_threshold: float | None = Field(default=None, gt=0, le=1)
    # Minutes a thread must be quiet before the sweep writes its work summary. ``ge=1``:
    # zero would summarize live conversations. The ceiling keeps the window inside a day,
    # past which the band would never appear in a normal week.
    work_summary_idle_minutes: int | None = Field(
        default=None, ge=1, le=WORK_SUMMARY_IDLE_MINUTES_MAX
    )
    # The composer ring's amber and red fullness. The `warn` < `alert` ordering is checked
    # against the merged values, since either may be omitted.
    context_warn_threshold: float | None = Field(default=None, gt=0, lt=1)
    context_alert_threshold: float | None = Field(default=None, gt=0, le=1)
    # Seconds a turn waits for the first token. A deploy-level ``None`` leaves it to the
    # inactivity watchdog.
    first_token_timeout_s: float | None = Field(default=None, gt=0)
    # Seconds a run may emit nothing before it is stopped; a deploy-level ``None`` disables it.
    inactivity_timeout_s: float | None = Field(default=None, gt=0)
    # Sub-agents running at once; ``null`` is no cap. ``ge=1``: 0 would disable the feature
    # through a number, which the tool catalog already does honestly.
    subagent_max_concurrent: int | None = Field(default=None, ge=1)


async def current_chat_settings(store: SettingsStore, owner_id: str) -> ChatSettings:
    """Every preference as it now stands: the runtime override, else the config default."""
    auto = await get_auto_compact(store, owner_id)
    context = await get_context_thresholds(store, owner_id)
    return ChatSettings(
        auto_compact_enabled=auto.enabled,
        auto_compact_threshold=auto.threshold,
        work_summary_idle_minutes=await get_work_summary_idle_minutes(store, owner_id),
        context_warn_threshold=context.warn,
        context_alert_threshold=context.alert,
        first_token_timeout_s=await get_first_token_timeout(store, owner_id),
        inactivity_timeout_s=await get_inactivity_timeout(store, owner_id),
        subagent_max_concurrent=await get_subagent_limit(store, owner_id),
    )


@dataclass(frozen=True)
class ChatUpdate:
    """An update that passed :func:`check_chat_settings`, with its merged thresholds."""

    body: ChatSettings
    thresholds: ContextThresholds | None


async def check_chat_settings(
    store: SettingsStore, owner_id: str, body: ChatSettings
) -> ChatUpdate:
    """Raise ``InvalidInputError`` for an update whose merged context thresholds invert."""
    return ChatUpdate(body, await _merged_thresholds(store, owner_id, body))


async def apply_chat_settings(
    store: SettingsStore, owner_id: str, update: ChatUpdate
) -> ChatSettings:
    """Persist the fields the update sets; each multi-field group is merged over its current
    values and written only when touched, so tuning one preference can't reset the rest."""
    body, thresholds = update.body, update.thresholds
    if body.first_token_timeout_s is not None:
        _ = await set_first_token_timeout(store, owner_id, body.first_token_timeout_s)
    if body.inactivity_timeout_s is not None:
        _ = await set_inactivity_timeout(store, owner_id, body.inactivity_timeout_s)
    if "subagent_max_concurrent" in body.model_fields_set:
        _ = await set_subagent_limit(store, owner_id, body.subagent_max_concurrent)
    if body.work_summary_idle_minutes is not None:
        _ = await set_work_summary_idle_minutes(store, owner_id, body.work_summary_idle_minutes)
    if body.auto_compact_enabled is not None or body.auto_compact_threshold is not None:
        auto = await get_auto_compact(store, owner_id)
        _ = await set_auto_compact(
            store,
            owner_id,
            AutoCompactSettings(
                enabled=auto.enabled
                if body.auto_compact_enabled is None
                else body.auto_compact_enabled,
                threshold=auto.threshold
                if body.auto_compact_threshold is None
                else body.auto_compact_threshold,
            ),
        )
    if thresholds is not None:
        _ = await set_context_thresholds(store, owner_id, thresholds)
    return await current_chat_settings(store, owner_id)


async def _merged_thresholds(
    store: SettingsStore, owner_id: str, body: ChatSettings
) -> ContextThresholds | None:
    """The context thresholds ``body`` would leave, or None when it sets neither.

    Checked on the merged pair: raising `warn` above a stored `alert` is the ordinary way
    to invert them, and a body carrying only that field satisfies every per-field bound."""
    if body.context_warn_threshold is None and body.context_alert_threshold is None:
        return None
    context = await get_context_thresholds(store, owner_id)
    warn = context.warn if body.context_warn_threshold is None else body.context_warn_threshold
    alert = context.alert if body.context_alert_threshold is None else body.context_alert_threshold
    try:
        return ContextThresholds(warn=warn, alert=alert)
    except ValidationError as exc:
        raise InvalidInputError(
            "the context warn threshold must be below the alert threshold "
            + f"(got warn {warn}, alert {alert})"
        ) from exc
