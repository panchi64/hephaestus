"""The task list and session files reach history as changes, through real turns."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

from pydantic_ai import ModelMessage, ModelRequest
from pydantic_ai.messages import StatePart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai_harness.planning import PlanItem as TaskItem
from pydantic_ai_harness.planning import TaskStatus

from agent import build_chat_orchestrator
from core.container import ServiceContainer
from core.db import init_db, make_engine
from core.vault import Vault
from runs import Run, RunRegistry, RunStatus
from runs.events import ContextInjected
from services.conversations import ConversationStore
from services.home.scratch import ScratchDirs
from services.task_list import ConversationTasks

OWNER = "operator"


@dataclass
class _Thread:
    store: ConversationStore
    conversation_id: str
    caps: ServiceContainer
    tasks: ConversationTasks
    files: Path
    sent: list[list[ModelMessage]] = field(default_factory=list[list[ModelMessage]])

    async def turn(self, prompt: str | None) -> Run:
        """One turn, or a regenerate of the reseated prompt when ``prompt`` is None."""

        async def stream(messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
            self.sent.append(list(messages))
            yield "ok"

        orchestrator = build_chat_orchestrator(
            prompt,
            model=FunctionModel(stream_function=stream),
            categories={},
            store=self.store,
            conversation_id=self.conversation_id,
            capabilities=self.caps,
        )
        leaf = await self.store.leaf_id(self.conversation_id) if prompt is None else None
        run = RunRegistry().submit(kind="chat", owner_id=OWNER, orchestrator=orchestrator)
        if leaf is not None:
            run.prompt_message_id = leaf
        _ = await run.wait()
        assert run.status is RunStatus.done
        return run

    async def set_task(self, content: str) -> None:
        # Completed, so no turn is sent back for leaving it open.
        item = TaskItem(id="1", content=content, status=TaskStatus.completed)
        assert await self.tasks.replace(OWNER, self.conversation_id, [item])

    async def opening_states(self) -> list[dict[str, StatePart]]:
        """The state recorded on each stored request, by key."""
        return [
            _states(message)
            for message in await self.store.model_history(self.conversation_id)
            if isinstance(message, ModelRequest)
        ]


def _states(message: ModelMessage) -> dict[str, StatePart]:
    return {part.key: part for part in message.parts if isinstance(part, StatePart)}


async def _thread(tmp_path: Path) -> _Thread:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    store = ConversationStore(engine, vault)
    await store.start()
    conversation_id = await store.create_conversation(OWNER)
    scratch = ScratchDirs(tmp_path / "work", excludes=())
    tasks = ConversationTasks(engine, vault)
    caps = ServiceContainer()
    caps.add(scratch)
    caps.add(tasks)
    files = scratch.path(conversation_id)
    files.mkdir(parents=True, exist_ok=True)
    for i in range(30):
        _ = (files / f"file_{i:02}.py").write_text("x")
    return _Thread(store, conversation_id, caps, tasks, files)


async def test_state_is_stated_once_and_then_as_a_change(tmp_path: Path):
    thread = await _thread(tmp_path)
    await thread.set_task("write it")
    first = await thread.turn("one")
    _ = await thread.turn("two")
    _ = (thread.files / "new.py").write_text("x")
    _ = await thread.turn("three")

    one, two, three = await thread.opening_states()
    assert set(one) == {"tasks", "session-files"}
    assert two == {}
    assert set(three) == {"session-files"}
    change = three["session-files"].change
    assert change is not None and "new.py" in change and "file_00.py" not in change
    assert one["tasks"].source.authority == "none"
    injected = [e.body for e in first.stream.replay() if isinstance(e.body, ContextInjected)]
    assert {"tasks", "workspace"} <= {body.contributor for body in injected}
    views = await thread.store.messages_view(thread.conversation_id)
    assert [view.role for view in views] == ["user", "assistant"] * 3
    await thread.store.stop()


async def test_a_regenerate_states_the_value_as_it_is_now(tmp_path: Path):
    thread = await _thread(tmp_path)
    await thread.set_task("first plan")
    _ = await thread.turn("one")
    await thread.set_task("second plan")
    _ = await thread.turn("two")

    answer = [
        m for m in await thread.store.messages_view(thread.conversation_id) if m.role == "assistant"
    ][-1]
    assert await thread.store.regenerate_point(thread.conversation_id, answer.id)
    await thread.set_task("third plan")
    _ = await thread.turn(None)

    stored = await thread.opening_states()
    assert "third plan" in str(stored[-1]["tasks"].content)
    sent = thread.sent[-1][-1]
    assert isinstance(sent, ModelRequest)
    assert "second plan" not in str(stored[-1]["tasks"].content)
    # What the next turn replays is what this one sent.
    _ = await thread.turn("three")
    assert str(thread.sent[-1][-3].parts) == str(sent.parts)
    await thread.store.stop()


async def test_emptying_the_task_list_withdraws_it_once(tmp_path: Path):
    thread = await _thread(tmp_path)
    await thread.set_task("write it")
    _ = await thread.turn("one")
    # A statement stored without a placement loads with the library's default.
    for state in (await thread.opening_states())[0].values():
        state.placement = "before_prompt"
    assert await thread.tasks.replace(OWNER, thread.conversation_id, [])
    _ = await thread.turn("two")
    _ = await thread.turn("three")

    _, two, three = await thread.opening_states()
    assert set(two) == {"tasks"}
    assert two["tasks"].withdrawn
    assert three == {}
    await thread.store.stop()


async def test_a_fold_states_the_value_again_in_full(tmp_path: Path):
    thread = await _thread(tmp_path)
    await thread.set_task("write it")
    for prompt in ("one", "two", "three", "four"):
        _ = await thread.turn(prompt)
    plan = await thread.store.compaction_plan(thread.conversation_id)
    assert plan is not None
    assert thread.store.record_compaction(
        thread.conversation_id,
        summary="SUMMARY",
        through_id=plan.through_id,
        expected_leaf_id=plan.expected_leaf_id,
        reason="manual",
    )

    _ = await thread.turn("five")

    restated = (await thread.opening_states())[-1]
    assert set(restated) == {"tasks", "session-files"}
    assert all(part.change is None for part in restated.values())
    await thread.store.stop()
