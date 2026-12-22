"""A background command's end is announced once: read from its folder on the host, which
the VM writes, and delivered to the thread that started it."""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast, override

import pytest
from fastapi import FastAPI
from pydantic_ai import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

from harness.manifests._inbox_dispatch import InboxDispatcher
from routes.deps import OPERATOR_ID, app_state
from services.registry import ModelRegistry
from services.subagents import SubagentParent
from services.vm.command_watch import KEEPALIVE_S, MAX_WATCHED, CommandWatch, Machines

from ._helpers import (
    client_app,
    register_stub_provider,
    sent_texts,
    settle,
    stub_resolution,
)
from ._json import json_body, s
from .test_agent_trees import EXPLORER
from .test_subagents_launch import launcher_of, records_of

COMMAND_ID = "a" * 32
FOLDER = f".pydantic-ai-harness/shell/{COMMAND_ID}"


@dataclass
class _Announced:
    said: list[tuple[str, str, str, bool]] = field(default_factory=list)

    async def __call__(self, owner_id: str, conversation_id: str, text: str, *, wake: bool) -> None:
        self.said.append((owner_id, conversation_id, text, wake))


class _Machines(Machines):
    def __init__(self) -> None:
        self.kept: list[tuple[str, float]] = []
        self.hooks: list[Callable[[str], None]] = []

    @override
    def keep(self, key: str, seconds: float) -> None:
        self.kept.append((key, seconds))

    @override
    def on_end(self, hook: Callable[[str], None]) -> None:
        self.hooks.append(hook)

    def end(self, key: str) -> None:
        for hook in self.hooks:
            hook(key)


def _publish(root: Path, text: str, command_id: str = COMMAND_ID) -> Path:
    folder = root / ".pydantic-ai-harness" / "shell" / command_id
    folder.mkdir(parents=True, exist_ok=True)
    status = folder / "status.json"
    _ = status.write_text(text)
    return status


def _watch_one(watch: CommandWatch, root: Path, *, conversation_id: str = "c1") -> None:
    watch.watch(
        owner_id=OPERATOR_ID,
        conversation_id=conversation_id,
        key="k",
        root=root,
        folder=FOLDER,
        command_id=COMMAND_ID,
        command="make   all\n# then wait",
    )


async def test_a_finish_is_announced_once_with_its_exit_code(tmp_path: Path):
    said = _Announced()
    watch = CommandWatch(said)
    _watch_one(watch, tmp_path)
    _ = _publish(tmp_path, '{"pid": 4, "exit_code": null}')

    await watch.sweep()
    assert said.said == []

    _ = _publish(tmp_path, '{"pid": 4, "exit_code": 3}')
    await watch.sweep()
    await watch.sweep()

    [(_, conversation_id, text, wake)] = said.said
    assert conversation_id == "c1" and wake
    assert COMMAND_ID in text and "exit code 3" in text
    assert "make all # then wait" in text
    assert "`shell_check_command`" in text


async def test_a_long_command_is_shortened_to_one_line(tmp_path: Path):
    said = _Announced()
    watch = CommandWatch(said)
    watch.watch(
        owner_id=OPERATOR_ID,
        conversation_id="c1",
        key="k",
        root=tmp_path,
        folder=FOLDER,
        command_id=COMMAND_ID,
        command="echo " + "x" * 1000,
    )
    _ = _publish(tmp_path, '{"pid": 4, "exit_code": 0}')

    await watch.sweep()

    assert len(said.said[0][2]) < 400


@pytest.mark.parametrize("finished", [True, False])
async def test_the_last_exit_code_in_a_notice_is_never_the_commands(tmp_path: Path, finished: bool):
    said, machines = _Announced(), _Machines()
    watch = CommandWatch(said, machines)
    watch.watch(
        owner_id=OPERATOR_ID,
        conversation_id="c1",
        key="k",
        root=tmp_path,
        folder=FOLDER,
        command_id=COMMAND_ID,
        command="echo exit code 1",
    )
    if finished:
        _ = _publish(tmp_path, '{"pid": 4, "exit_code": 0}')
    else:
        machines.end("k")

    await watch.sweep()

    found = re.findall(r"exit code (\d+)", said.said[0][2])
    assert (found[-1:] == ["0"]) if finished else (found == [])


@pytest.mark.parametrize(
    "status",
    [
        "",
        "{",
        "[]",
        "[" * 3000,
        '{"pid": 4}',
        '{"pid": 4, "exit_code": "0"}',
        '{"pid": 4, "exit_code": true}',
        '{"pid": 4, "exit_code": 100000}',
        '{"pid": 4, "exit_code": 0, "pad": "' + "x" * 5000 + '"}',
    ],
)
async def test_a_status_that_is_not_the_wrappers_is_not_a_finish(tmp_path: Path, status: str):
    said = _Announced()
    watch = CommandWatch(said)
    _watch_one(watch, tmp_path)
    _ = _publish(tmp_path, status)

    await watch.sweep()

    assert said.said == []


async def test_a_linked_status_is_not_read(tmp_path: Path):
    said = _Announced()
    watch = CommandWatch(said)
    root = tmp_path / "session"
    _watch_one(watch, root)
    outside = _publish(tmp_path / "outside", '{"pid": 4, "exit_code": 0}')
    status = _publish(root, "")
    status.unlink()
    status.symlink_to(outside)

    await watch.sweep()
    assert said.said == []

    status.unlink()
    status.parent.rmdir()
    status.parent.symlink_to(outside.parent)
    await watch.sweep()
    assert said.said == []


async def test_a_fifo_for_a_status_does_not_hang(tmp_path: Path):
    said = _Announced()
    watch = CommandWatch(said)
    _watch_one(watch, tmp_path)
    status = _publish(tmp_path, "")
    status.unlink()
    os.mkfifo(status)

    async with asyncio.timeout(5):
        await watch.sweep()

    assert said.said == []


async def test_a_forgotten_command_is_not_announced(tmp_path: Path):
    said = _Announced()
    watch = CommandWatch(said)
    _watch_one(watch, tmp_path)
    watch.forget("k", COMMAND_ID)
    _ = _publish(tmp_path, '{"pid": 4, "exit_code": 0}')

    await watch.sweep()

    assert said.said == []


async def test_a_held_command_waits_for_its_release(tmp_path: Path):
    said = _Announced()
    watch = CommandWatch(said)
    _watch_one(watch, tmp_path)
    _ = _publish(tmp_path, '{"pid": 4, "exit_code": 0}')
    held = watch.hold("k", COMMAND_ID)
    assert held is not None

    await watch.sweep()
    assert said.said == []

    watch.release(held)
    await watch.sweep()
    assert len(said.said) == 1


@pytest.mark.parametrize(("age", "wakes"), [(0.0, True), (KEEPALIVE_S, False)])
async def test_an_ended_vm_leaves_the_result_unknown(tmp_path: Path, age: float, wakes: bool):
    said, machines, now = _Announced(), _Machines(), [100.0]
    watch = CommandWatch(said, machines, clock=lambda: now[0])
    _watch_one(watch, tmp_path)
    now[0] += age
    machines.end("other")
    await watch.sweep()
    assert said.said == []

    machines.end("k")
    await watch.sweep()
    await watch.sweep()

    [(_, _, text, wake)] = said.said
    assert wake is wakes
    assert "exit code and result are unknown" in text


async def test_a_command_that_finished_before_its_vm_ended_keeps_its_exit_code(tmp_path: Path):
    said, machines = _Announced(), _Machines()
    watch = CommandWatch(said, machines)
    _watch_one(watch, tmp_path)
    _ = _publish(tmp_path, '{"pid": 4, "exit_code": 7}')
    machines.end("k")

    await watch.sweep()

    assert "exit code 7" in said.said[0][2]


async def test_a_pending_command_keeps_its_vm_only_up_to_the_cap(tmp_path: Path):
    now = [100.0]
    machines = _Machines()
    watch = CommandWatch(_Announced(), machines, clock=lambda: now[0])
    _watch_one(watch, tmp_path)

    await watch.sweep()
    [(key, seconds)] = machines.kept
    assert key == "k" and 2.0 < seconds < 60.0

    now[0] += KEEPALIVE_S - 1.0
    await watch.sweep()
    assert machines.kept[-1][1] == 1.0

    now[0] += 1.0
    await watch.sweep()
    assert len(machines.kept) == 2


async def test_stopping_tells_each_thread_without_waking_it(tmp_path: Path):
    said, now = _Announced(), [100.0]
    watch = CommandWatch(said, clock=lambda: now[0])
    _watch_one(watch, tmp_path, conversation_id="old")
    now[0] += KEEPALIVE_S
    for command_id, conversation_id in (("b" * 32, "c1"), ("c" * 32, "c2")):
        watch.watch(
            owner_id=OPERATOR_ID,
            conversation_id=conversation_id,
            key="k",
            root=tmp_path,
            folder=f".pydantic-ai-harness/shell/{command_id}",
            command_id=command_id,
            command="make",
        )

    await watch.stop()
    await watch.stop()

    assert sorted((c, wake) for _, c, _, wake in said.said) == [("c1", False), ("c2", False)]
    assert all("ended with its computer" in text for _, _, text, _ in said.said)


async def test_stopping_is_not_held_up_by_one_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("services.vm.command_watch.STOP_TIMEOUT_S", 0.1)
    said: list[str] = []

    async def announce(owner_id: str, conversation_id: str, text: str, *, wake: bool) -> None:
        del owner_id, text, wake
        if conversation_id == "stuck":
            _ = await asyncio.Event().wait()
        if conversation_id == "broken":
            raise RuntimeError("no")
        said.append(conversation_id)

    watch = CommandWatch(announce)
    for number, conversation_id in enumerate(("stuck", "broken", "fine")):
        watch.watch(
            owner_id=OPERATOR_ID,
            conversation_id=conversation_id,
            key="k",
            root=tmp_path,
            folder=FOLDER,
            command_id=f"{number:032x}",
            command="make",
        )

    async with asyncio.timeout(5):
        await watch.stop()

    assert said == ["fine"]


async def test_a_command_pending_at_shutdown_is_told_at_the_next_boot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    gate = asyncio.Event()
    gate.set()
    seen = _model(monkeypatch, gate)
    home = tmp_path / "home"
    home.mkdir()
    async with client_app(home=home) as (client, app):
        sent = json_body(await client.post("/chat", json={"prompt": "build it"}))
        conversation_id = s(sent["conversation_id"])
        await settle(app)
        _watch_one(_wired(app), tmp_path, conversation_id=conversation_id)
    assert _notices(seen) == []

    async with client_app(home=home) as (_client, app):
        for _ in range(100):
            if _notices(seen):
                break
            await asyncio.sleep(0.02)
        await settle(app)

    [notice] = _notices(seen)
    assert "ended with its computer" in notice


async def test_a_locked_private_thread_hears_once_its_area_opens(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    gate = asyncio.Event()
    gate.set()
    seen = _model(monkeypatch, gate)
    home = tmp_path / "home"
    home.mkdir()
    async with client_app(home=home) as (client, app):
        sent = json_body(await client.post("/chat", json={"prompt": "build it"}))
        conversation_id = s(sent["conversation_id"])
        await settle(app)
        _ = await client.post("/private/pin", json={"pin": "4821"})
        moved = await client.put(
            f"/conversations/{conversation_id}/private", json={"private": True}
        )
        assert moved.status_code == 200
        _ = await client.post("/private/lock")
        _watch_one(_wired(app), tmp_path, conversation_id=conversation_id)
        _ = _publish(tmp_path, '{"pid": 4, "exit_code": 0}')

        await _wired(app).sweep()
        await settle(app)
        assert _notices(seen) == []

    async with client_app(home=home) as (client, app):
        inbox = app_state(app).runs.inbox(conversation_id, OPERATOR_ID)
        async with asyncio.timeout(5):
            while not inbox.messages:
                await asyncio.sleep(0.01)
        await _dispatcher(app).dispatch(OPERATOR_ID, conversation_id)
        await settle(app)
        assert _notices(seen) == []

        opened = await client.post("/private/unlock", json={"pin": "4821"})
        assert opened.status_code == 200
        await _dispatcher(app).drain()
        await settle(app)
        assert len(_notices(seen)) == 1
        assert inbox.messages == ()


async def test_the_oldest_is_dropped_past_the_bound(tmp_path: Path):
    said = _Announced()
    watch = CommandWatch(said)
    ids = [f"{n:032x}" for n in range(MAX_WATCHED + 1)]
    for command_id in ids:
        watch.watch(
            owner_id=OPERATOR_ID,
            conversation_id="c1",
            key="k",
            root=tmp_path,
            folder=f".pydantic-ai-harness/shell/{command_id}",
            command_id=command_id,
            command="true",
        )
        _ = _publish(tmp_path, '{"pid": 4, "exit_code": 0}', command_id)

    await watch.sweep()

    assert len(said.said) == MAX_WATCHED
    assert not any(ids[0] in text for _, _, text, _ in said.said)


# -- delivery, as the manifest wires it ----------------------------------------------


def _model(monkeypatch: pytest.MonkeyPatch, gate: asyncio.Event) -> list[list[str]]:
    """Records what each request newly carries and holds its answer on ``gate``."""
    seen: list[list[str]] = []

    async def stream_fn(messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        seen.append(sent_texts(messages[-1]))
        _ = await gate.wait()
        yield "ok"

    async def resolve_detailed(self: ModelRegistry, _role: str, **_kwargs: object):
        return await stub_resolution(self, FunctionModel(stream_function=stream_fn))

    register_stub_provider(monkeypatch)
    monkeypatch.setattr(ModelRegistry, "resolve_detailed", resolve_detailed)
    return seen


def _notices(seen: list[list[str]]) -> list[str]:
    return [text for request in seen for text in request if COMMAND_ID in text]


def _dispatcher(app: FastAPI) -> InboxDispatcher:
    dispatcher = cast(object, app.state.inbox_dispatcher)
    assert isinstance(dispatcher, InboxDispatcher)
    return dispatcher


def _wired(app: FastAPI) -> CommandWatch:
    return app_state(app).capabilities.get(CommandWatch)


async def test_a_finish_wakes_an_idle_thread_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    gate = asyncio.Event()
    gate.set()
    seen = _model(monkeypatch, gate)
    async with client_app() as (client, app):
        sent = json_body(await client.post("/chat", json={"prompt": "build it"}))
        conversation_id = s(sent["conversation_id"])
        await settle(app)
        runs = app_state(app).runs
        before = len(runs.list())
        _watch_one(_wired(app), tmp_path, conversation_id=conversation_id)
        _ = _publish(tmp_path, '{"pid": 4, "exit_code": 2}')

        await _wired(app).sweep()
        await settle(app)
        await _wired(app).sweep()
        await settle(app)

        assert len(runs.list()) == before + 1
        [notice] = _notices(seen)
        assert "exit code 2" in notice
        assert runs.inbox(conversation_id, OPERATOR_ID).messages == ()


async def test_a_live_run_is_given_the_notice_and_nothing_is_said_twice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    gate = asyncio.Event()
    seen = _model(monkeypatch, gate)
    async with client_app() as (client, app):
        sent = json_body(await client.post("/chat", json={"prompt": "build it"}))
        conversation_id = s(sent["conversation_id"])
        runs = app_state(app).runs
        before = len(runs.list())
        _watch_one(_wired(app), tmp_path, conversation_id=conversation_id)
        _ = _publish(tmp_path, '{"pid": 4, "exit_code": 0}')

        await _wired(app).sweep()
        assert len(runs.list()) == before
        [queued] = runs.inbox(conversation_id, OPERATOR_ID).messages
        assert queued.source == "system" and queued.notice == "command-finished"

        gate.set()
        await settle(app)

        assert len(_notices(seen)) == 1
        assert runs.inbox(conversation_id, OPERATOR_ID).messages == ()


async def test_a_spawned_agent_that_has_ended_is_not_woken(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    gate = asyncio.Event()
    gate.set()
    seen = _model(monkeypatch, gate)
    async with client_app() as (_client, app):
        root = await app_state(app).conversations.create_conversation(OPERATOR_ID, title="root")
        launched = await launcher_of(app).launch(
            OPERATOR_ID,
            EXPLORER,
            "look",
            handle="reader",
            parent=SubagentParent(conversation_id=root),
        )
        await settle(app)
        runs = app_state(app).runs
        before = len(runs.list())
        _watch_one(_wired(app), tmp_path, conversation_id=launched.conversation_id)
        _ = _publish(tmp_path, '{"pid": 4, "exit_code": 0}')

        await _wired(app).sweep()
        await settle(app)

        assert len(runs.list()) == before
        assert _notices(seen) == []
        assert runs.inbox(launched.conversation_id, OPERATOR_ID).messages == ()


async def test_an_agent_waiting_on_its_own_hears_of_its_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    gate = asyncio.Event()
    gate.set()
    seen = _model(monkeypatch, gate)
    async with client_app() as (_client, app):
        root = await app_state(app).conversations.create_conversation(OPERATOR_ID, title="root")
        launched = await launcher_of(app).launch(
            OPERATOR_ID,
            EXPLORER,
            "look",
            handle="reader",
            parent=SubagentParent(conversation_id=root),
        )
        await settle(app)
        await records_of(app).reopen(launched.subagent_id, launched.run_id)
        _watch_one(_wired(app), tmp_path, conversation_id=launched.conversation_id)
        _ = _publish(tmp_path, '{"pid": 4, "exit_code": 1}')

        await _wired(app).sweep()
        await settle(app)

        assert any("exit code 1" in text for text in _notices(seen))


async def test_a_deleted_thread_gets_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    gate = asyncio.Event()
    gate.set()
    seen = _model(monkeypatch, gate)
    async with client_app() as (client, app):
        sent = json_body(await client.post("/chat", json={"prompt": "build it"}))
        conversation_id = s(sent["conversation_id"])
        await settle(app)
        _watch_one(_wired(app), tmp_path, conversation_id=conversation_id)
        _ = _publish(tmp_path, '{"pid": 4, "exit_code": 0}')
        assert (await client.delete(f"/conversations/{conversation_id}")).is_success
        runs = app_state(app).runs
        before = len(runs.list())

        await _wired(app).sweep()
        await settle(app)

        assert len(runs.list()) == before
        assert _notices(seen) == []
        assert runs.inbox(conversation_id, OPERATOR_ID).messages == ()
