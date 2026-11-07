"""The operator's chat preferences: ``GET``/``PUT /chat/settings``."""

from __future__ import annotations

from fastapi import APIRouter, Request

from routes import deps
from routes.deps import OPERATOR_ID
from services.chat_preferences import (
    ChatSettings,
    apply_chat_settings,
    check_chat_settings,
    current_chat_settings,
)

router = APIRouter(prefix="/chat", tags=["chat"])


@router.get("/settings", response_model=ChatSettings)
async def get_chat_settings(request: Request) -> ChatSettings:
    """The operator's chat preferences (the runtime overrides, else the config defaults)."""
    return await current_chat_settings(deps.settings_store(request), OPERATOR_ID)


@router.put("/settings", response_model=ChatSettings)
async def update_chat_settings(body: ChatSettings, request: Request) -> ChatSettings:
    """Persist the fields the body sets, leaving the rest unchanged."""
    store = deps.settings_store(request)
    update = await check_chat_settings(store, OPERATOR_ID, body)
    return await apply_chat_settings(store, OPERATOR_ID, update)
