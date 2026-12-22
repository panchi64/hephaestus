"""Erasing, once per install, what threads deleted by older versions left behind.

Deleting a thread takes its routine runs' text, notifications, previews and versions along
(``services/conversations/teardown.py``); older versions left some of them. It runs once and
not at every start, so a later fault can't erase anything unnoticed.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from functools import partial
from typing import Protocol

from sqlalchemy import Engine
from sqlmodel import Session

from core.db import in_session
from services.settings_store import SettingsStore

logger = logging.getLogger(__name__)


class Erase(Protocol):
    """Erases one table's leftovers in the caller's transaction. Returns how many went."""

    def __call__(self, session: Session, /, owner_id: str) -> int: ...


async def erase_once(
    engine: Engine,
    settings: SettingsStore,
    owner_id: str,
    done_key: str,
    steps: Sequence[tuple[str, Erase]],
) -> None:
    """Run each named step in a transaction of its own, unless the setting ``done_key`` says
    they ran before. It is written only after them all, so a failure is tried again at the
    next start; the app opens either way."""
    try:
        if await settings.get(owner_id, done_key) == "true":
            return
        for name, erase in steps:
            count = await in_session(engine, partial(erase, owner_id=owner_id))
            logger.info("deleted threads: erased %d leftover %s", count, name)
        await settings.set(owner_id, done_key, "true")
    except Exception:
        logger.exception("deleted threads: a cleanup failed and will run at the next start")
