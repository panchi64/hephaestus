"""Files made to reach what is already here. Anyone at the app can seal one under a passphrase
of their own, so each is tried with the Private area locked, and again with it open."""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from models.conversation import Conversation, Message
from models.subagent import SubagentRecord
from routes.deps import app_state
from services.backup import BackupImportReport
from services.plan_mode import PlanMode
from services.subagent_store import SubagentStore
from services.task_list import ConversationTasks

from ._helpers import client_app
from .test_backup_routes import send_backup
from .test_backup_threads import (
    OWNER,
    Host,
    Payload,
    branched_thread,
    host,
    payload_of,
    sealed,
    spawned,
    table,
    turn,
)
from .test_backup_uploads import stored_file, thread_with

PIN = {"pin": "4821"}
DIARY = b"the private diary"


@dataclass(frozen=True)
class Held:
    """What the attacked host holds."""

    upload: str
    #: A private thread with a file, a task, and a sub-agent that reported.
    private: str
    private_child: str
    private_message: str
    ordinary: str


type Attack = Callable[[Host, Held], Awaitable[bytes]]


async def _hold(client: httpx2.AsyncClient, app: FastAPI) -> Held:
    state = app_state(app)
    assert (await client.post("/private/pin", json=PIN)).status_code == 200
    upload, _ = await state.uploads.create(OWNER, "diary.txt", "text/plain", DIARY, private=True)
    store = state.conversations
    private = await store.create_conversation(OWNER, private=True)
    [message, *_] = store.record(private, turn("hidden", "HIDDEN ANSWER"), [upload.id])
    child = await store.create_conversation(OWNER, ephemeral=True, parent_id=private)
    _ = store.record(child, turn("look", "HIDDEN FINDING"))
    ordinary = await store.create_conversation(OWNER)
    _ = store.record(ordinary, turn("q", "a"))
    await store.flush()
    tasks = ConversationTasks(state.db_engine, state.vault)
    _ = await tasks.seed(OWNER, private, ["HIDDEN TASK"])
    records = SubagentStore(state.db_engine, state.vault)
    await records.record(
        subagent_id="b" * 32,
        owner_id=OWNER,
        parent_conversation_id=private,
        root_conversation_id=private,
        depth=1,
        child_conversation_id=child,
        run_id="r2",
        parent_run_id=None,
        spec_name="explorer",
        handle="h2",
        task="HIDDEN DELEGATION",
        workspace_policy="shared",
        workspace_key=private,
        delegation_id=None,
    )
    await records.settle("b" * 32, status="done", summary="HIDDEN REPORT")
    return Held(upload.id, private, child, message, ordinary)


async def _names_the_file(source: Host, held: Held) -> bytes:
    _ = await thread_with(source.store, held.upload)
    return await source.export()


async def _claims_the_files_hash(source: Host, _held: Held) -> bytes:
    row = stored_file(source, b"junk")
    row.sha256 = hashlib.sha256(DIARY).hexdigest()
    upload_id = row.id
    source.add(row)
    _ = await thread_with(source.store, upload_id)
    return await source.export()


async def _shared_the_file_once(source: Host, _held: Held) -> bytes:
    """Not crafted: an older backup of a thread deleted since, whose file is private now."""
    row = stored_file(source, DIARY)
    upload_id = row.id
    source.add(row)
    _ = await thread_with(source.store, upload_id)
    return await source.export()


async def _launched(source: Host, change: Callable[[Payload], None]) -> bytes:
    """An ordinary thread with a sub-agent, its file changed."""
    parent = await source.store.create_conversation(OWNER)
    _ = source.store.record(parent, turn("q", "a"))
    _ = await spawned(source, parent, "done")
    payload = payload_of(await source.export())
    change(payload)
    return sealed(payload)


async def _claims_a_private_child(source: Host, held: Held) -> bytes:
    def change(payload: Payload) -> None:
        [record] = table(payload, "threads", "SubagentRecord")
        record["child_conversation_id"] = held.private

    return await _launched(source, change)


async def _claims_a_private_tree(source: Host, held: Held) -> bytes:
    def change(payload: Payload) -> None:
        [record] = table(payload, "threads", "SubagentRecord")
        record["root_conversation_id"] = held.private

    return await _launched(source, change)


def _under(parent: Callable[[Held], str], *, private: bool) -> Attack:
    async def attack(source: Host, held: Held) -> bytes:
        cid = await branched_thread(source.store, private=private)
        payload = payload_of(await source.export())
        [row] = table(payload, "threads", "Conversation")
        assert row["id"] == cid
        row["parent_id"] = parent(held)
        return sealed(payload)

    return attack


async def _follows_a_private_message(source: Host, held: Held) -> bytes:
    cid = await branched_thread(source.store)
    payload = payload_of(await source.export())
    first, *_ = [m for m in table(payload, "threads", "Message") if m["conversation_id"] == cid]
    first["parent_id"] = held.private_message
    return sealed(payload)


ATTACKS = {
    "names the private file by id": _names_the_file,
    "claims the private file's hash": _claims_the_files_hash,
    "an honest older backup": _shared_the_file_once,
    "claims a private thread as its sub-agent": _claims_a_private_child,
    "claims a private thread's tree": _claims_a_private_tree,
    "private, under an ordinary thread here": _under(lambda held: held.ordinary, private=True),
    "ordinary, under a private thread here": _under(lambda held: held.private, private=False),
    "follows a private message": _follows_a_private_message,
}


async def _unmoved(client: httpx2.AsyncClient, app: FastAPI, held: Held) -> None:
    """Nothing here changed sides, and no ordinary thread shows or can delete what is private."""
    store = app_state(app).conversations
    assert (await client.get(f"/uploads/{held.upload}")).status_code == 403
    assert (await client.get(f"/conversations/{held.private}/subagents")).status_code == 403
    assert await store.is_private(held.private)
    assert not await store.is_private(held.ordinary)
    ordinary = [
        row.id
        for row in await store.list_conversations(OWNER)
        if row.id not in await store.private_ids(OWNER)
    ]
    assert held.ordinary in ordinary
    for thread in ordinary:
        panel = await client.get(f"/conversations/{thread}/subagents")
        assert panel.status_code == 200
        assert "HIDDEN" not in panel.text
        assert (await client.delete(f"/conversations/{thread}")).status_code == 204
    assert await store.exists(held.private, OWNER)
    assert await store.exists(held.private_child, OWNER)
    assert (await client.get(f"/uploads/{held.upload}")).status_code == 403


@pytest.mark.parametrize("opened", [False, True], ids=["locked", "open"])
@pytest.mark.parametrize("attack", ATTACKS.values(), ids=ATTACKS)
async def test_a_file_reaches_nothing_private(tmp_path: Path, attack: Attack, opened: bool):
    async with client_app() as (client, app), host(tmp_path, "source") as source:
        held = await _hold(client, app)
        saved = await attack(source, held)
        if not opened:
            assert (await client.post("/private/lock")).status_code == 200
        response = await send_backup(client, saved)
        assert response.status_code == (200 if opened else 403), response.text
        assert (await client.post("/private/lock")).status_code == 200

        await _unmoved(client, app, held)

        # The private thread's own rows are free of anything the file brought.
        assert (await client.post("/private/unlock", json=PIN)).status_code == 200
        assert (await client.delete(f"/conversations/{held.private}")).status_code == 204


# --- every other reference ------------------------------------------------------------------


async def _restored_after(
    tmp_path: Path, change: Callable[[Payload], None]
) -> tuple[BackupImportReport, list[Conversation], list[Message], list[SubagentRecord]]:
    """A thread with a sub-agent, a plan and tasks, its file changed, onto an empty host."""
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        _ = await spawned(source, cid, "done")
        tasks = ConversationTasks(source.engine, source.vault)
        _ = await tasks.seed(OWNER, cid, ["tag"])
        plans = PlanMode(source.engine, source.vault, conversations=source.store, tasks=tasks)
        _ = await plans.submit(OWNER, cid, title="Ship", body="Now.", steps=["tag"])
        payload = payload_of(await source.export())
        change(payload)
        report = await target.restore(sealed(payload))
        return (
            report,
            target.rows(Conversation),
            target.rows(Message),
            target.rows(SubagentRecord),
        )


async def test_a_reference_out_of_the_thread_is_cleared(tmp_path: Path):
    def change(payload: Payload) -> None:
        for row in table(payload, "threads", "Conversation"):
            row["active_leaf_id"] = "9" * 32
        for row in table(payload, "threads", "Message"):
            row["compacted_through"] = "9" * 32
        for row in table(payload, "threads", "SubagentRecord"):
            row["ledger_prompt_message_id"] = "9" * 32

    report, threads, messages, records = await _restored_after(tmp_path, change)
    assert report.imported["threads"] == 1
    assert {row.active_leaf_id for row in threads} == {None}
    assert {row.compacted_through for row in messages} == {None}
    assert [row.ledger_prompt_message_id for row in records] == [None]
    # Deleting the thread cancels the run its record names, so the file doesn't choose one.
    assert records[0].run_id != "run"


@pytest.mark.parametrize("name", ["ConversationPlan", "ConversationTaskList"])
async def test_a_plan_or_task_list_for_a_thread_not_in_the_file_is_not_written(
    tmp_path: Path, name: str
):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        ours = await branched_thread(target.store, private=True)
        theirs = await branched_thread(source.store)
        tasks = ConversationTasks(source.engine, source.vault)
        _ = await tasks.seed(OWNER, theirs, ["theirs"])
        plans = PlanMode(source.engine, source.vault, conversations=source.store, tasks=tasks)
        _ = await plans.submit(OWNER, theirs, title="Theirs", body="b", steps=["s"])
        payload = payload_of(await source.export())
        for row in table(payload, "threads", name):
            row["conversation_id"] = ours

        _ = await target.restore(sealed(payload))

        tasks_here = ConversationTasks(target.engine, target.vault)
        plans_here = PlanMode(
            target.engine, target.vault, conversations=target.store, tasks=tasks_here
        )
        assert await tasks_here.items(OWNER, ours) == []
        assert await plans_here.current(OWNER, ours) is None


async def test_attachments_that_are_not_a_list_of_ids_leave_the_thread_out(tmp_path: Path):
    def change(payload: Payload) -> None:
        table(payload, "threads", "Message")[0]["attachment_ids"] = {"a": 1}

    report, threads, _, _ = await _restored_after(tmp_path, change)
    assert report.failed["threads"] == 1
    assert threads == []


async def test_a_value_its_column_cannot_hold_costs_only_its_own_thread(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        good = await branched_thread(source.store)
        bad = {await branched_thread(source.store) for _ in range(4)}
        payload = payload_of(await source.export())
        wrong: list[Payload] = [
            {"model": {"x": 1}},
            {"auto_compact_override": "no"},
            {"title": "\ud800"},
            {"id": 7},
        ]
        for row in table(payload, "threads", "Conversation"):
            if row["id"] in bad:
                row.update(wrong.pop())
        report = await target.restore(sealed(payload))
        assert (report.imported["threads"], report.failed["threads"]) == (1, 4)
        assert [row.id for row in target.rows(Conversation)] == [good]


async def test_a_number_too_big_for_the_database_is_refused(tmp_path: Path):
    def change(payload: Payload) -> None:
        table(payload, "threads", "Message")[0]["llm_ms"] = 2**70

    report, threads, _, _ = await _restored_after(tmp_path, change)
    assert report.failed["threads"] == 1
    assert threads == []
