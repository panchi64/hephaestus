"""The notifications, previews and versions that threads deleted by older versions left
behind, erased once (``services/leftovers.py``)."""

from __future__ import annotations

import re

from sqlalchemy import delete
from sqlmodel import Session, col, select

from harness.manifest import FeatureManifest, FeatureRuntime, HarnessContext
from models.artifact import Artifact
from models.conversation import Conversation
from models.notification import Notification
from models.subagent import SubagentRecord
from models.trace_span import TraceSpan
from models.workspace_history import WorkspaceSnapshot
from routes.deps import OPERATOR_ID
from services.leftovers import erase_once
from services.settings_store import SettingsStore
from services.workspace import scratch_key
from services.workspace_history import WorkspaceHistoryStore

#: The setting that records the cleanup was done.
DONE_KEY = "cleanup.deleted_threads"

_ID = re.compile(r"[0-9a-f]{32}")


def erase_notifications(session: Session, owner_id: str) -> int:
    ids = session.exec(
        select(Notification.id)
        .where(Notification.owner_id == owner_id)
        .where(col(Notification.conversation_id).is_not(None))
        .where(col(Notification.conversation_id).not_in(select(Conversation.id)))
    ).all()
    _ = session.exec(delete(Notification).where(col(Notification.id).in_(ids)))
    return len(ids)


def erase_previews(session: Session, owner_id: str) -> int:
    keys = _keys_of_deleted_threads(session, owner_id)
    ids = session.exec(
        select(Artifact.id)
        .where(Artifact.owner_id == owner_id)
        .where(col(Artifact.conversation_id).in_(keys))
    ).all()
    _ = session.exec(delete(Artifact).where(col(Artifact.id).in_(ids)))
    return len(ids)


def _keys_of_deleted_threads(session: Session, owner_id: str) -> set[str]:
    """The keys previews and versions are stored under that name a thread with no row.

    A key can be a run's id instead, for a run made in no thread, so one is taken for a
    thread's only when it is an id, every row under it says which run made it, and no run is
    known by it. A delegation's key names the thread it was delegated from."""
    rows = [
        row
        for model in (Artifact, WorkspaceSnapshot)
        for row in session.exec(
            select(model.conversation_id, model.run_id).where(model.owner_id == owner_id)
        ).all()
    ]
    runs = {run_id for _key, run_id in rows}
    for column in (
        SubagentRecord.run_id,
        SubagentRecord.parent_run_id,
        TraceSpan.run_id,
        Notification.run_id,
    ):
        runs |= set(session.exec(select(column).distinct()).all())
    unexplained = {scratch_key(key) for key, run_id in rows if run_id is None}
    alive: set[str] = set()
    for thread, parent, workspace in session.exec(
        select(Conversation.id, Conversation.parent_id, Conversation.workspace_key)
    ).all():
        alive |= {thread, parent or thread, scratch_key(workspace or thread)}

    def is_gone(thread: str) -> bool:
        return _ID.fullmatch(thread) is not None and thread not in alive | runs | unexplained

    return {key for key, _run_id in rows if is_gone(scratch_key(key))}


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    history = ctx.services.get(WorkspaceHistoryStore)

    def erase_versions(session: Session, owner_id: str) -> int:
        return history.delete_in(session, owner_id, _keys_of_deleted_threads(session, owner_id))

    # Awaited, so it is over before anything can write a row. Opening a version's list of
    # files needs the key.
    if ctx.vault.is_unlocked:
        await erase_once(
            ctx.engine,
            ctx.services.get(SettingsStore),
            OPERATOR_ID,
            DONE_KEY,
            # The previews go first: a version kept back keeps its preview, and both are
            # judged by the rows of either table.
            (
                ("notifications", erase_notifications),
                ("previews", erase_previews),
                ("versions", erase_versions),
            ),
        )
    return FeatureRuntime()


MANIFEST = FeatureManifest(name="deleted-threads", after=("views",), build=_build)
