"""The one cleanup of what threads deleted by older versions left behind."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlmodel import Session, col, delete, select

import harness.manifests.deleted_threads as cleanup
import plugins.routines as routines
from core.db import in_session
from models._fields import new_id
from models.app_setting import AppSetting
from models.artifact import Artifact
from models.notification import Notification
from models.subagent import SubagentRecord
from models.workspace_history import WorkspaceBlob, WorkspaceSnapshot
from plugins.routines.models import ScheduledTask, TaskRun
from plugins.routines.services.leftovers import DONE_KEY as ROUTINES_DONE_KEY
from routes.deps import OPERATOR_ID, AppState, app_state
from services.leftovers import erase_once
from services.settings_store import SettingsStore
from services.workspace_history import WorkspaceHistoryStore

from ._helpers import client_app

SECRET = "zebrafinch settlement"
DONE_KEYS = (cleanup.DONE_KEY, ROUTINES_DONE_KEY)


class Install:
    """An install whose leftovers are written as an older version left them."""

    def __init__(self, state: AppState) -> None:
        self.state: AppState = state

    async def leave(self, key: str, *, run_id: str | None = None) -> None:
        """One of each kind of row naming ``key``, with ``key`` in what each says."""
        run = run_id or new_id()
        vault = self.state.conversations.vault

        def add(session: Session) -> None:
            task = ScheduledTask(
                owner_id=OPERATOR_ID,
                kind="agent",
                title_enc=vault.encrypt_str("Audit"),
                prompt_enc=vault.encrypt_str("audit"),
                schedule_type="once",
                output="chat",
                pre_authorized=[],
                enabled=False,
            )
            session.add(task)
            session.flush()
            session.add(
                TaskRun(
                    task_id=task.id,
                    run_id=new_id(),
                    conversation_id=key,
                    finished_at=datetime.now(UTC),
                    outcome="success",
                    summary_enc=vault.encrypt_str(SECRET),
                )
            )
            session.add(
                Notification(
                    owner_id=OPERATOR_ID,
                    kind="system",
                    title_enc=vault.encrypt_str(SECRET),
                    conversation_id=key,
                )
            )

        await in_session(self.state.conversations.engine, add)
        await self.show(key, run_id=run)

    async def show(self, key: str, *, run_id: str | None) -> None:
        """A version and its preview stored under ``key``."""
        artifact = await self.state.artifacts.publish(
            OPERATOR_ID, key, filename="a.txt", content=SECRET.encode(), run_id=run_id
        )
        _ = await self.state.workspace_history.capture(
            OPERATOR_ID,
            key,
            run_id=run_id,
            files={"a.txt": SECRET.encode(), "own.txt": key.encode()},
            preview_artifact_id=artifact.id,
        )

    async def add(self, row: Notification | TaskRun | SubagentRecord) -> None:
        await in_session(self.state.conversations.engine, lambda session: session.add(row))

    async def not_cleaned_yet(self) -> None:
        def forget(session: Session) -> None:
            _ = session.exec(delete(AppSetting).where(col(AppSetting.key).in_(DONE_KEYS)))

        await in_session(self.state.conversations.engine, forget)

    async def is_marked(self) -> bool:
        done = await self.state.settings_store.get_many(OPERATOR_ID, DONE_KEYS)
        return done == dict.fromkeys(DONE_KEYS, "true")

    async def left(self) -> dict[str, list[str | None]]:
        """The keys each table still names; for routine runs, those that still say something."""

        def read(session: Session) -> dict[str, list[str | None]]:
            said = select(TaskRun.conversation_id).where(col(TaskRun.summary_enc).is_not(None))
            return {
                "runs": list(session.exec(said).all()),
                "notifications": list(session.exec(select(Notification.conversation_id)).all()),
                "previews": list(session.exec(select(Artifact.conversation_id)).all()),
                "versions": list(session.exec(select(WorkspaceSnapshot.conversation_id)).all()),
            }

        found = await in_session(self.state.conversations.engine, read)
        return {name: sorted(keys, key=str) for name, keys in found.items()}


def _all(*keys: str | None) -> dict[str, list[str | None]]:
    named = sorted(keys, key=str)
    return {kind: named for kind in ("runs", "notifications", "previews", "versions")}


async def test_each_leftover_of_a_deleted_thread_is_erased_once(tmp_path: Path):
    gone, later = new_id(), new_id()
    async with client_app(home=tmp_path) as (_client, app):
        install = Install(app_state(app))
        assert await install.is_marked()  # a new install has nothing to erase
        await install.not_cleaned_yet()
        await install.leave(gone)
        assert await install.left() == _all(gone)

    async with client_app(home=tmp_path) as (_client, app):
        install = Install(app_state(app))
        assert await install.left() == _all()
        assert await install.is_marked()

        def kept(session: Session) -> tuple[TaskRun, int]:
            return session.exec(select(TaskRun)).one(), len(
                session.exec(select(WorkspaceBlob)).all()
            )

        run, blobs = await in_session(install.state.conversations.engine, kept)
        assert (run.outcome, run.finished_at is not None, blobs) == ("success", True, 0)
        await install.leave(later)

    async with client_app(home=tmp_path) as (_client, app):
        assert await Install(app_state(app)).left() == _all(later)


async def test_what_no_deleted_thread_left_is_kept(tmp_path: Path):
    async with client_app(home=tmp_path) as (_client, app):
        install = Install(app_state(app))
        await install.not_cleaned_yet()
        store = install.state.conversations
        thread = await store.create_conversation(OPERATOR_ID)
        private = await store.create_conversation(OPERATOR_ID, private=True)
        child = await store.create_conversation(OPERATOR_ID, parent_id=thread, ephemeral=True)
        compared = await store.create_conversation(OPERATOR_ID, ephemeral=True)
        gone = new_id()
        kept = [thread, private, child, compared]
        for key in (*kept, gone):
            await install.leave(key)
        # Rows that never had a thread.
        vault = store.vault
        await install.add(
            Notification(owner_id=OPERATOR_ID, kind="reminder", title_enc=vault.encrypt_str("r"))
        )

        def loose_run(session: Session) -> None:
            task = session.exec(select(ScheduledTask)).first()
            assert task is not None
            session.add(TaskRun(task_id=task.id, summary_enc=vault.encrypt_str("no thread")))

        await in_session(store.engine, loose_run)

    async with client_app(home=tmp_path) as (_client, app):
        left = await Install(app_state(app)).left()
        shown = sorted(kept, key=str)
        assert left["previews"] == left["versions"] == shown
        assert left["runs"] == left["notifications"] == sorted([*kept, None], key=str)


async def test_a_preview_that_may_not_be_a_threads_is_kept(tmp_path: Path):
    stateless, parent_run, unexplained, foreign = new_id(), new_id(), new_id(), "scratch-7"
    absent_parent, gone = new_id(), new_id()
    async with client_app(home=tmp_path) as (_client, app):
        install = Install(app_state(app))
        await install.not_cleaned_yet()
        store = install.state.conversations
        # Made in no thread, so kept under its run's id, directly or by a delegation.
        await install.show(stateless, run_id=stateless)
        await install.show(f"{stateless}/w-1", run_id=stateless)
        # The run is only known by another table.
        await install.show(parent_run, run_id=new_id())
        await install.add(
            SubagentRecord(
                owner_id=OPERATOR_ID,
                parent_conversation_id=new_id(),
                child_conversation_id=new_id(),
                run_id=new_id(),
                parent_run_id=parent_run,
                spec_name="explorer",
                task_enc=store.vault.encrypt_str("find it"),
            )
        )
        # One row under the key doesn't say which run made it.
        await install.show(unexplained, run_id=new_id())
        await install.show(unexplained, run_id=None)
        await install.show(foreign, run_id=new_id())
        # A live thread still works in the workspace of a parent that is gone.
        _ = await store.create_conversation(OPERATOR_ID, workspace_key=f"{absent_parent}/w-2")
        await install.show(absent_parent, run_id=new_id())
        # A delegation of a deleted thread goes with it.
        await install.show(gone, run_id=new_id())
        await install.show(f"{gone}/w-3", run_id=new_id())

    async with client_app(home=tmp_path) as (_client, app):
        left = await Install(app_state(app)).left()
        kept = [
            stateless,
            f"{stateless}/w-1",
            parent_run,
            unexplained,
            unexplained,
            foreign,
            absent_parent,
        ]
        assert left["previews"] == left["versions"] == sorted(kept)


@pytest.mark.parametrize(
    "step", ["erase_run_summaries", "erase_notifications", "erase_previews", "versions", "marker"]
)
async def test_a_failure_midway_leaves_no_marker_and_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, step: str
):
    gone = new_id()
    async with client_app(home=tmp_path) as (_client, app):
        install = Install(app_state(app))
        await install.not_cleaned_yet()
        await install.leave(gone)

    def broken(*_args: object, **_kwargs: object) -> int:
        raise RuntimeError("disk full")

    with monkeypatch.context() as patched:
        if step == "versions":
            patched.setattr(WorkspaceHistoryStore, "delete_in", broken)
        elif step == "marker":
            real = SettingsStore.set

            async def refuses(self: SettingsStore, owner: str, key: str, value: str):
                if key in DONE_KEYS:
                    raise RuntimeError("disk full")
                await real(self, owner, key, value)

            patched.setattr(SettingsStore, "set", refuses)
        else:
            patched.setattr(routines if step == "erase_run_summaries" else cleanup, step, broken)
        async with client_app(home=tmp_path) as (client, app):
            # The app still opens.
            assert (await client.get("/notifications")).status_code == 200
            assert not await Install(app_state(app)).is_marked()

    with caplog.at_level(logging.INFO, logger=erase_once.__module__):
        async with client_app(home=tmp_path) as (_client, app):
            install = Install(app_state(app))
            assert await install.left() == _all()
            assert await install.is_marked()
    assert SECRET not in caplog.text and gone not in caplog.text
