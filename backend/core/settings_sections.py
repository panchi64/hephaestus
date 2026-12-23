"""The settings-dialog sections the backend links to, by the ids the frontend gives them."""

from __future__ import annotations

from enum import StrEnum


class SettingsSection(StrEnum):
    DISCORD = "discord"
    MEMORY = "memory"
    MODELS = "models"
    OFFLINE = "offline"
    PLATFORM_VM = "platform-vm"
    WEB_SEARCH = "web-search"
