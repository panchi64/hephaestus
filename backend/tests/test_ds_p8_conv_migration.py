"""The migration that gives a thread's row its message count and sealed preview."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlmodel import Session

from core.db import ALEMBIC_INI, make_engine
from models.conversation import Conversation, Message

BEFORE, AFTER = "d3a6f18b5c20", "c0f4a81d6e37"
ADDED = {"message_count", "last_preview_enc"}


def _columns(url: str) -> set[str]:
    engine = make_engine(url)
    try:
        return {column["name"] for column in inspect(engine).get_columns("conversations")}
    finally:
        engine.dispose()


def _rows(url: str, sql: str) -> list[tuple[object, ...]]:
    engine = make_engine(url)
    try:
        with Session(engine) as session:
            found = session.connection().exec_driver_sql(sql).all()
            return [tuple(cast("tuple[object, ...]", row)) for row in found]
    finally:
        engine.dispose()


def test_the_columns_come_and_go_and_the_threads_stay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setenv("HEPHAESTUS_DB_URL", url)
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", url)

    command.upgrade(config, AFTER)
    assert _columns(url) >= ADDED
    engine = make_engine(url)
    with Session(engine) as session:
        session.add(
            Conversation(id="c", owner_id="o", title_enc="t", message_count=1, last_preview_enc="p")
        )
        session.flush()
        session.add(
            Message(
                id="m",
                conversation_id="c",
                seq=0,
                kind="request",
                text="x",
                blob="y",
                attachment_ids=[],
            )
        )
        session.commit()
    engine.dispose()

    command.downgrade(config, BEFORE)
    assert not _columns(url) & ADDED
    assert _rows(url, "SELECT id, title_enc FROM conversations") == [("c", "t")]

    command.upgrade(config, AFTER)
    assert _columns(url) >= ADDED
    assert _rows(
        url, "SELECT id, title_enc, message_count, last_preview_enc FROM conversations"
    ) == [("c", "t", None, None)]
    assert _rows(url, "SELECT id, conversation_id, text FROM messages") == [("m", "c", "x")]
