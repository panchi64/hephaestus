"""Putting one turn's changes to the operator's project folders, memory and drafts back, from
its checkpoints: whatever wrote them, a file tool, a VM command or a sub-agent the turn
started.

- ``GET /conversations/{id}/turns/put-back?messageId=`` — what the turn holding that
  message changed, by project. Writes nothing.
- ``POST /conversations/{id}/turns/put-back`` — restore it. A path changed again since the
  turn left it is reported and left alone.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from core.exceptions import gone
from routes import deps
from routes.camel import CamelModel
from routes.deps import OPERATOR_ID
from routes.thread_folders import folders_of
from services.home.checkpoints import SHARED_STORES, ChangeStatus, Checkpoints, Turn
from services.home.paths import DRAFTS, MEMORY
from services.library import LibraryFolders
from services.memory import MemoryStore

router = APIRouter(
    prefix="/conversations", tags=["projects"], dependencies=[Depends(deps.private_gate)]
)


class TurnFileOut(CamelModel):
    path: str
    status: ChangeStatus


class TurnProjectOut(CamelModel):
    project_id: str
    name: str
    files: list[TurnFileOut]


class TurnChangesOut(CamelModel):
    projects: list[TurnProjectOut]
    #: The added folders the thread may write, by name: they are never snapshotted.
    not_covered: list[str] = []


class PutBackIn(CamelModel):
    message_id: str


class PutBackSkippedOut(CamelModel):
    project_id: str
    path: str
    reason: str


class PutBackOut(CamelModel):
    reverted: int
    skipped: list[PutBackSkippedOut]


async def _turn(request: Request, conversation_id: str, message_id: str) -> Turn:
    if not await deps.store(request).exists(conversation_id, OPERATOR_ID):
        raise gone("thread")
    prompts = await deps.store(request).turn_prompt_ids(conversation_id, message_id)
    if not prompts:
        raise gone("message")
    return Turn(conversation_id, prompts[0])


def _shared_roots(request: Request) -> dict[str, Path]:
    caps = deps.capabilities(request)
    roots: dict[str, Path] = {}
    memory = caps.get_optional(MemoryStore)
    if memory is not None:
        roots[SHARED_STORES[MEMORY]] = memory.folder.root
    folders = caps.get_optional(LibraryFolders)
    if folders is not None:
        roots[SHARED_STORES[DRAFTS]] = folders.drafts
    return roots


async def _roots(request: Request) -> dict[str, Path]:
    """Each project's folder, and the memory's and drafts'."""
    return {**(await deps.projects(request).workspace_roots(OPERATOR_ID)), **_shared_roots(request)}


async def _changed(request: Request, turn: Turn) -> dict[str, list[TurnFileOut]]:
    """The files the turn changed in each project, and in the memory and drafts."""
    checkpoints = deps.capabilities(request).get(Checkpoints)
    found: dict[str, list[TurnFileOut]] = {}
    for project_id, root in (await _roots(request)).items():
        changes = await checkpoints.changes(turn, project_id, root)
        if changes:
            found[project_id] = [TurnFileOut(path=c.path, status=c.status) for c in changes]
    return found


@router.get("/{conversation_id}/turns/put-back", response_model=TurnChangesOut)
async def preview_put_back(
    request: Request,
    conversation_id: str,
    message_id: Annotated[str, Query(alias="messageId")],
) -> TurnChangesOut:
    turn = await _turn(request, conversation_id, message_id)
    changed = await _changed(request, turn)
    projects = await deps.projects(request).list(OPERATOR_ID, include_archived=True)
    added = await folders_of(request).list(OPERATOR_ID, conversation_id)
    names = {
        SHARED_STORES[MEMORY]: "Memory",
        SHARED_STORES[DRAFTS]: "Drafts",
        **{view.id: view.name for view in projects},
    }
    return TurnChangesOut(
        projects=[
            TurnProjectOut(project_id=pid, name=names.get(pid, pid), files=files)
            for pid, files in changed.items()
        ],
        not_covered=[view.root.name for view in added if view.writable],
    )


@router.post("/{conversation_id}/turns/put-back", response_model=PutBackOut)
async def put_back_turn(request: Request, conversation_id: str, body: PutBackIn) -> PutBackOut:
    """409 while the conversation has a turn running."""
    turn = await _turn(request, conversation_id, body.message_id)
    checkpoints = deps.capabilities(request).get(Checkpoints)
    await deps.after_restore(request)
    deps.claim_conversation(request, conversation_id)
    reverted = 0
    skipped: list[PutBackSkippedOut] = []
    try:
        for project_id, root in (await _roots(request)).items():
            report = await checkpoints.put_back(turn, project_id, root)
            reverted += len(report.reverted)
            skipped.extend(
                PutBackSkippedOut(project_id=project_id, path=path, reason=reason)
                for path, reason in report.skipped
            )
    finally:
        deps.release_conversation(request, conversation_id)
    return PutBackOut(reverted=reverted, skipped=skipped)
