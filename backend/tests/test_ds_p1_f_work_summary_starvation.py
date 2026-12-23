"""Failing threads in back-off must not occupy the work-summary sweep's batch."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import final, override

from pydantic_ai import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sqlmodel import Session

from agent.work_summary import summarize_work
from core.config import Settings
from core.db import init_db, make_engine
from core.vault import Vault
from models.conversation import Conversation
from runs import RunRegistry
from services.conversations import ConversationStore
from services.registry import ResolvedModel
from services.settings_store import SettingsStore
from services.work_summaries import BackgroundModels, WorkSummaryService

OWNER = "op"


@final
class _Registry(BackgroundModels):
    def __init__(self, model: Model) -> None:
        self._model: Model = model

    @override
    async def resolve_background(
        self,
        *,
        owner_id: str,
        override_endpoint_id: str | None = None,
        override_model: str | None = None,
    ) -> ResolvedModel:
        return ResolvedModel(model=self._model, reasoning_off={}, context_window=128_000)


async def _seeded(store: ConversationStore, *, age_minutes: float) -> str:
    conversation_id = await store.create_conversation(OWNER)
    history: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart(content="ask")]),
        ModelResponse(parts=[TextPart(content="detail " * 800)]),
    ]
    _ = store.record(conversation_id, history)
    await store.flush()
    with Session(store.engine) as session:
        conversation = session.get_one(Conversation, conversation_id)
        conversation.updated_at = datetime.now(UTC) - timedelta(minutes=age_minutes)
        session.commit()
    return conversation_id


async def test_threads_in_back_off_leave_the_batch_to_older_stale_ones(tmp_path: Path):
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    store = ConversationStore(engine, vault)
    await store.start()
    settings_engine = make_engine("sqlite:///:memory:")
    init_db(settings_engine)

    batch = Settings().work_summary_max_per_sweep
    healthy = await _seeded(store, age_minutes=600)
    for _ in range(batch):
        _ = await _seeded(store, age_minutes=60)
    calls = {"n": 0}

    async def respond(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        calls["n"] += 1
        if calls["n"] <= batch:
            raise RuntimeError("the endpoint is down")
        return ModelResponse(parts=[TextPart(content="an account")])

    service = WorkSummaryService(
        store=store,
        settings_store=SettingsStore(settings_engine),
        models=_Registry(FunctionModel(respond)),
        runs=RunRegistry(),
        vault=vault,
        settings=Settings(),
        owner_id=OWNER,
        summarize=summarize_work,
    )
    assert await service.sweep() == 0
    assert await service.sweep() == 1
    with Session(engine) as session:
        assert session.get_one(Conversation, healthy).work_summary_enc is not None
