"""Threads in a backup: what comes back, what is left alone, and what never travels."""

from __future__ import annotations

import gzip
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from io import BytesIO
from pathlib import Path

import pytest
from pydantic import JsonValue
from pydantic_ai import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from sqlalchemy import Engine
from sqlmodel import Session, col, func, select

from core.db import init_db, make_engine, read_session
from core.vault import Vault
from models._fields import utcnow
from models._table import Table
from models.approval_grant import ApprovalGrant
from models.conversation import Conversation, Message
from models.egress_grant import EgressGrant
from models.parked_turn import ParkedTurnRecord
from models.project import Project
from models.subagent import SubagentRecord
from models.upload import Upload
from services.backup import (
    BackupImportReport,
    BackupSecretError,
    BackupService,
    discover_entities,
    sections,
)
from services.backup.envelope import open_file, seal
from services.conversations import ConversationStore, ModelChoice
from services.plan_mode import PlanMode
from services.private_area import PIN_VERIFIER_KEY, PrivateArea
from services.settings_store import SettingsStore
from services.subagent_store import SubagentStore
from services.task_list import ConversationTasks

from ._json import arr, obj, parse_json, s

OWNER = "operator"
SECRET = "correct horse battery staple"

type Payload = dict[str, JsonValue]


@dataclass
class Host:
    """A whole standalone install: its own database, login vault and key."""

    engine: Engine
    vault: Vault
    backup: BackupService
    store: ConversationStore
    settings: SettingsStore

    async def export(self, include: list[str] | None = None) -> bytes:
        await self.store.flush()
        file, _ = await self.backup.export(OWNER, SECRET, include=include, private_open=True)
        return b"".join(file.chunks())

    async def restore(self, saved: bytes) -> BackupImportReport:
        return await self.backup.import_backup(OWNER, SECRET, BytesIO(saved))

    def rows[T: Table](self, model: type[T]) -> list[T]:
        with read_session(self.engine) as session:
            return list(session.exec(select(model)).all())

    def messages(self, conversation_id: str) -> list[dict[str, object]]:
        """A thread's stored messages, opened, without their vectors."""
        with read_session(self.engine) as session:
            rows = session.exec(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(col(Message.seq))
            ).all()
        return [
            {
                **row.model_dump(exclude={"embedding_enc", "embedding_model", "embedding_dim"}),
                "text": self.vault.decrypt_str(row.text),
                "blob": self.vault.decrypt_str(row.blob),
            }
            for row in rows
        ]

    def add(self, *rows: Table) -> None:
        with Session(self.engine, expire_on_commit=False) as session:
            session.add_all(rows)
            session.commit()


@asynccontextmanager
async def host(tmp_path: Path, name: str) -> AsyncGenerator[Host]:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / f"{name}-keyfile.json")
    await vault.setup(f"{name}-password")
    settings = SettingsStore(engine)
    store = ConversationStore(engine, vault)
    await store.start()
    try:
        yield Host(engine, vault, BackupService(engine, vault, settings), store, settings)
    finally:
        await store.stop()


def turn(prompt: str, answer: str) -> list[ModelMessage]:
    return [
        ModelRequest(parts=[UserPromptPart(content=prompt)]),
        ModelResponse(parts=[TextPart(content=answer)], model_name="model-a"),
    ]


async def branched_thread(store: ConversationStore, *, private: bool = False) -> str:
    """A thread with two versions of its first answer, a pin, an attachment, a turn after the
    answer that was kept, and a compaction checkpoint."""
    cid = await store.create_conversation(OWNER, "Deploy checklist", private=private)
    prompt_id, first_answer = store.record(
        cid, turn("how do we deploy", "on thursdays"), attachment_ids=["f" * 32]
    )
    assert await store.regenerate_point(cid, first_answer)
    _ = store.record(cid, [ModelResponse(parts=[TextPart(content="on fridays")])])
    assert await store.switch_version(cid, first_answer, 0)
    assert await store.set_pin(cid, prompt_id, True)
    leaf = store.record(cid, turn("and who signs off", "the release lead"))[-1]
    checkpoint = store.record_compaction(
        cid, summary="They ship.", through_id=leaf, expected_leaf_id=leaf, reason="manual"
    )
    assert checkpoint is not None
    await store.flush()
    return cid


async def test_a_thread_round_trips_onto_an_empty_host(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        tasks = ConversationTasks(source.engine, source.vault)
        plans = PlanMode(source.engine, source.vault, conversations=source.store, tasks=tasks)
        _ = await tasks.seed(OWNER, cid, ["tag the release"])
        _ = await plans.submit(OWNER, cid, title="Ship it", body="Carefully.", steps=["tag"])

        report = await target.restore(await source.export())

        # The thread, not its messages, is what the operator counts.
        assert report.imported["threads"] == 1
        assert report.failed["threads"] == 0
        assert target.messages(cid) == source.messages(cid)
        assert any(row["compacted"] for row in target.messages(cid))
        assert any(row["pinned"] for row in target.messages(cid))

        here, there = await target.store.tree(cid), await source.store.tree(cid)
        assert here.active_leaf_id == there.active_leaf_id
        assert [n.id for n in here.active_path()] == [n.id for n in there.active_path()]
        first_answer = here.active_path()[1].id
        assert len(here.siblings(first_answer)) == 2
        assert await target.store.model_history(cid) == await source.store.model_history(cid)

        summary = await target.store.get_summary(cid, OWNER)
        assert summary is not None and summary.title == "Deploy checklist"
        tasks_here = ConversationTasks(target.engine, target.vault)
        assert [t.content for t in await tasks_here.items(OWNER, cid)] == ["tag the release"]
        plan = await PlanMode(
            target.engine, target.vault, conversations=target.store, tasks=tasks_here
        ).current(OWNER, cid)
        assert plan is not None and plan.body == "Carefully."


async def test_a_restored_thread_can_be_continued(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        _ = await target.restore(await source.export())

        before = len(target.messages(cid))
        _ = await target.store.tree(cid)
        _ = target.store.record(cid, turn("one more", "done"))
        await target.store.flush()
        assert len(target.messages(cid)) == before + 2


async def test_importing_twice_adds_nothing(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        envelope = await source.export()
        _ = await target.restore(envelope)
        before = target.messages(cid)

        again = await target.restore(envelope)

        assert again.imported["threads"] == 0
        assert again.skipped["threads"] == 1
        assert target.messages(cid) == before


async def test_a_thread_that_grew_on_both_sides_is_left_as_it_is_here(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        _ = await target.restore(await source.export())
        _ = source.store.record(cid, turn("source only", "yes"))
        _ = await target.store.tree(cid)
        _ = target.store.record(cid, turn("target only", "yes"))
        await target.store.flush()
        other = await branched_thread(source.store)
        before = target.messages(cid)

        report = await target.restore(await source.export())

        assert report.imported["threads"] == 1
        assert report.skipped["threads"] == 1
        assert target.messages(cid) == before
        assert target.messages(other) == source.messages(other)
        texts = {str(row["text"]) for row in target.messages(cid)}
        assert "target only" in texts and "source only" not in texts


async def test_a_deleted_thread_comes_back_over_what_its_deletion_left(tmp_path: Path):
    async with host(tmp_path, "source") as source:
        cid = await branched_thread(source.store)
        tasks = ConversationTasks(source.engine, source.vault)
        _ = await tasks.seed(OWNER, cid, ["tag the release"])
        before = source.messages(cid)
        envelope = await source.export()
        # The store deletes the thread alone, so its task list still holds the unique slot.
        await source.store.delete_conversation(cid)

        report = await source.restore(envelope)

        assert report.imported["threads"] == 1
        assert source.messages(cid) == before
        assert [t.content for t in await tasks.items(OWNER, cid)] == ["tag the release"]


async def test_private_threads_travel_uncounted_and_stay_private(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        ordinary = await branched_thread(source.store)
        hidden = await branched_thread(source.store, private=True)
        before = {item.name: item.count for item in await source.backup.counts(OWNER)}
        file, manifest = await source.backup.export(OWNER, SECRET, private_open=True)

        report = await target.restore(b"".join(file.chunks()))

        assert before["threads"] == 1
        assert {i.name: i.count for i in manifest.items}["threads"] == 1
        assert report.imported["threads"] == 1
        assert await target.store.private_ids(OWNER) == {hidden}
        assert target.messages(hidden) == source.messages(hidden)
        assert not await target.store.is_private(ordinary)


async def test_the_pin_stays_behind_so_a_new_one_opens_the_restored_threads(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        await PrivateArea(source.vault, source.settings, source.store).set_pin(OWNER, "4821")
        await source.settings.set(OWNER, "chat.work_summary_idle_minutes", "7")

        _ = await target.restore(await source.export())

        assert await target.settings.get(OWNER, "chat.work_summary_idle_minutes") == "7"
        assert await target.settings.get(OWNER, PIN_VERIFIER_KEY) is None
        area = PrivateArea(target.vault, target.settings, target.store)
        await area.set_pin(OWNER, "9999")
        assert area.is_unlocked()


def table(payload: Payload, section: str, name: str) -> list[dict[str, JsonValue]]:
    """One table's rows inside an opened file, there to be changed."""
    return [obj(row) for row in arr(obj(obj(payload["sections"])[section])[name])]


async def spawned(source: Host, parent: str, status: str) -> tuple[str, str]:
    """A sub-agent of ``parent``: its record's id and its thread's."""
    child = await source.store.create_conversation(
        OWNER,
        ephemeral=True,
        parent_id=parent,
        workspace_key=parent,
        model_choice=ModelChoice(endpoint_id="e" * 32, model="gone"),
    )
    _ = source.store.record(child, turn("find it", "found it"))
    record_id = f"{len(source.rows(SubagentRecord)):032x}"
    records = SubagentStore(source.engine, source.vault)
    await records.record(
        subagent_id=record_id,
        owner_id=OWNER,
        parent_conversation_id=parent,
        root_conversation_id=parent,
        depth=1,
        child_conversation_id=child,
        run_id="run",
        parent_run_id=None,
        spec_name="explorer",
        handle="finder",
        task="find it",
        workspace_policy="shared",
        workspace_key=parent,
        delegation_id="d1",
    )
    if status != "running":
        await records.settle(record_id, status=status, summary="found it")
    return record_id, child


async def test_a_sub_agent_comes_with_its_thread_and_its_transcript(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        done, child = await spawned(source, cid, "done")
        working, _ = await spawned(source, cid, "running")

        report = await target.restore(await source.export())

        assert report.imported["threads"] == 1  # a sub-agent's thread is not one of theirs
        assert target.messages(child) == source.messages(child)
        records = SubagentStore(target.engine, target.vault)
        rows = {row.id: row for row in await records.tree(cid, OWNER)}
        assert records.view(rows[done]).summary == "found it"
        assert rows[done].status == "done"
        # Its run did not come along, so it must not look alive or hold a slot.
        assert rows[working].status == "stopped"
        assert await records.live(OWNER) == []
        binding = await target.store.binding(child)
        assert binding.workspace_key == ""
        assert binding.model_choice == ModelChoice()


async def test_a_sub_agent_woken_after_reporting_keeps_its_report(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        woken, _ = await spawned(source, cid, "done")
        handing_over, _ = await spawned(source, cid, "running")
        records = SubagentStore(source.engine, source.vault)
        await records.reopen(woken, "run-2", standing="done")
        await records.hold_report(handing_over, status="failed", summary="couldn't find it")

        _ = await target.restore(await source.export())

        rows = {row.id: row for row in target.rows(SubagentRecord)}
        assert rows[woken].status == "done"
        assert rows[handing_over].status == "failed"
        assert {row.filed_status or row.standing_status for row in rows.values()} == {None}


@pytest.mark.parametrize("since", ["ordinary", "private"])
async def test_a_deleted_sub_agent_thread_comes_back_under_its_parent(tmp_path: Path, since: str):
    """On the side of the Private area its parent is on now, whatever the file says."""
    async with host(tmp_path, "source") as source:
        cid = await branched_thread(source.store)
        _, child = await spawned(source, cid, "done")
        await source.store.flush()
        assert await source.store.open_child(child, OWNER) == cid
        before = source.messages(child)
        saved = await source.export()
        await source.store.delete_conversation(child)
        _ = await source.store.set_private(cid, since == "private")

        report = await source.restore(saved)

        assert source.messages(child) == before
        assert await source.store.family_ids(cid) == {cid, child}
        assert await source.store.is_private(child) is (since == "private")
        expected = (0, 0) if since == "private" else (1, 1)
        assert (report.imported["threads"], report.skipped["threads"]) == expected
        assert report.failed["threads"] == 0


@pytest.mark.parametrize("opened", [True, False])
@pytest.mark.parametrize("since", ["ordinary", "private"])
async def test_a_sub_agent_thread_this_host_never_knew_is_left_out_and_said(
    tmp_path: Path, opened: bool, since: str
):
    """Its parent is here, and nothing here says the two belong together. Only an opened one
    is a thread the operator counts, and none is while the parent is private."""
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        _ = await target.restore(await source.export())
        _ = await target.store.set_private(cid, since == "private")
        _, child = await spawned(source, cid, "done")
        await source.store.flush()
        if opened:
            _ = await source.store.open_child(child, OWNER)

        report = await target.restore(await source.export())

        private = since == "private"
        assert report.failed["threads"] == (1 if opened and not private else 0)
        assert (report.sub_agents_failed, report.private_failed) == (not private, private)
        assert not await target.store.exists(child, OWNER)


async def test_the_report_of_a_sub_agent_whose_thread_was_deleted_is_kept(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        record_id, child = await spawned(source, cid, "done")
        await source.store.flush()
        await source.store.delete_conversation(child)

        report = await target.restore(await source.export())

        [row] = target.rows(SubagentRecord)
        view = SubagentStore(target.engine, target.vault).view(row)
        assert (view.subagent_id, view.status, view.summary) == (record_id, "done", "found it")
        # A thread that comes back later isn't tied to this one by what a file said.
        assert view.conversation_id != child
        assert not any(report.failed.values())


async def test_what_was_still_queued_for_a_deleted_thread_stays_out_of_the_restored_one(
    tmp_path: Path,
):
    async with host(tmp_path, "source") as source:
        store = source.store
        cid = await branched_thread(store)
        saved, before = await source.export(), len(source.messages(cid))
        await store.stop()  # Nothing recorded from here is written until it starts again.
        _ = store.record(cid, turn("queued", "before the deletion"))
        await store.delete_conversation(cid)
        _ = store.record(cid, turn("stopped", "after the deletion"))

        _ = await source.restore(saved)
        assert len(await store.history(cid)) > 0
        _ = store.record(cid, turn("one more", "done"))
        await store.start()
        await store.flush()

        assert [row["text"] for row in source.messages(cid)[before:]] == ["one more", "done"]


async def test_an_opened_thread_whose_parent_stayed_behind_stands_alone(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        pane = await source.store.create_conversation(OWNER, ephemeral=True)
        _, child = await spawned(source, pane, "done")
        await source.store.flush()
        _ = await source.store.open_child(child, OWNER)

        report = await target.restore(await source.export())

        assert (report.imported["threads"], report.failed["threads"]) == (1, 0)
        assert await target.store.family_ids(child) == {child}


async def test_scratch_threads_stay_behind_with_what_they_spawned(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        pane = await source.store.create_conversation(OWNER, ephemeral=True)
        _ = source.store.record(pane, turn("compare", "this"))
        _ = await spawned(source, pane, "done")

        report = await target.restore(await source.export())

        assert report.imported["threads"] == 0
        assert target.rows(Conversation) == []
        assert target.rows(Message) == []
        assert target.rows(SubagentRecord) == []


async def test_permissions_and_parked_runs_are_not_restored(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        cid = await branched_thread(source.store)
        _ = await source.store.set_permission_level(cid, "full")
        source.add(
            ApprovalGrant(
                owner_id=OWNER,
                conversation_id=cid,
                tool_name="shell_run_command",
                expires_at=utcnow() + timedelta(hours=1),
            ),
            EgressGrant(owner_id=OWNER, conversation_id=cid, domain="example.com"),
        )

        _ = await target.restore(await source.export())

        assert (await target.store.binding(cid)).permission == "auto"
        assert target.rows(ApprovalGrant) == []
        assert target.rows(EgressGrant) == []
        exported = {entity.name for entity in discover_entities()}
        assert ParkedTurnRecord.__name__ not in exported


async def test_a_project_that_is_not_here_leaves_the_thread_unfiled(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        project = Project(
            owner_id=OWNER, name="Site", slug="site", root_path_enc=source.vault.encrypt_str("/a")
        )
        project_id = project.id
        source.add(project)
        cid = await source.store.create_conversation(OWNER, project_id=project_id)
        _ = source.store.record(cid, turn("q", "a"))

        _ = await target.restore(await source.export(["threads"]))
        assert (await target.store.binding(cid)).project_id is None


async def test_a_thread_follows_its_project_to_the_twin_that_is_here(tmp_path: Path):
    """Sections import in dependency order: `settings` holds projects and must be merged
    before `threads`, whatever the alphabet says about a later rename."""
    order = sections()
    assert all(order.index(name) < order.index("threads") for name in ("settings", "uploads"))
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        theirs = Project(
            owner_id=OWNER, name="Site", slug="site", root_path_enc=source.vault.encrypt_str("/a")
        )
        ours = Project(
            owner_id=OWNER, name="Web", slug="web", root_path_enc=target.vault.encrypt_str("/a")
        )
        their_id, our_id = theirs.id, ours.id
        source.add(theirs)
        target.add(ours)
        cid = await source.store.create_conversation(OWNER, project_id=their_id)
        _ = source.store.record(cid, turn("q", "a"))

        _ = await target.restore(await source.export())
        assert (await target.store.binding(cid)).project_id == our_id


def payload_of(saved: bytes) -> Payload:
    return obj(parse_json(gzip.decompress(open_file(SECRET, BytesIO(saved)).payload)))


def sealed(payload: Payload) -> bytes:
    return b"".join(seal(SECRET, gzip.compress(json.dumps(payload).encode())).chunks())


async def test_vectors_are_neither_exported_nor_taken_from_a_file(tmp_path: Path):
    async with host(tmp_path, "source") as source:
        _ = await branched_thread(source.store)
        payload = payload_of(await source.export())
        [message, *_] = arr(obj(obj(payload["sections"])["threads"])["Message"])
        assert not {key for key in obj(message) if key.startswith("embedding")}
        assert "workspace_key" not in obj(
            arr(obj(obj(payload["sections"])["threads"])["Conversation"])[0]
        )


async def test_a_damaged_thread_is_reported_and_left_out_whole(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        good, bad = await branched_thread(source.store), await branched_thread(source.store)
        payload = payload_of(await source.export())
        for message in arr(obj(obj(payload["sections"])["threads"])["Message"]):
            if s(obj(message)["conversation_id"]) == bad and obj(message)["seq"] == 1:
                obj(message)["parent_id"] = "0" * 32

        report = await target.restore(sealed(payload))

        assert report.imported["threads"] == 1
        assert report.failed["threads"] == 1
        assert [row.id for row in target.rows(Conversation)] == [good]
        assert target.messages(bad) == []


async def test_a_file_from_before_threads_still_imports(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        await source.settings.set(OWNER, "chat.work_summary_idle_minutes", "7")
        payload = payload_of(await source.export())
        groups = obj(payload["sections"])
        for name in ("threads", "calendar", "uploads"):
            del groups[name]
        # Older files carry the verifier, sealed under a key that stayed behind.
        arr(obj(groups["preferences"])["AppSetting"]).append(
            {"id": "a" * 32, "owner_id": OWNER, "key": PIN_VERIFIER_KEY, "value": "stale"}
        )

        report = await target.restore(sealed(payload))

        assert report.imported["preferences"] >= 1
        assert report.imported["threads"] == 0
        assert report.unknown == ()
        assert await target.settings.get(OWNER, PIN_VERIFIER_KEY) is None


async def test_columns_this_build_does_not_have_are_reported(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        _ = await branched_thread(source.store)
        payload = payload_of(await source.export())
        table(payload, "threads", "Message")[0]["reaction"] = "wave"

        report = await target.restore(sealed(payload))

        assert report.imported["threads"] == 1
        assert report.unread == {"threads": ["Message.reaction"]}


async def test_a_wrong_passphrase_writes_nothing(tmp_path: Path):
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        _ = await branched_thread(source.store)
        envelope = await source.export()
        with pytest.raises(BackupSecretError):
            _ = await target.backup.import_backup(OWNER, "wrong", BytesIO(envelope))
        with read_session(target.engine) as session:
            for model in (Conversation, Message, Upload):
                assert session.exec(select(func.count()).select_from(model)).one() == 0
