"""Putting one turn's changes to the operator's project folders back, from its checkpoints:
whatever wrote them, a file tool, a VM command or a sub-agent the turn started.

- ``GET /conversations/{id}/turns/put-back?messageId=`` — what the turn holding that
  message changed, by project. Writes nothing.
- ``POST /conversations/{id}/turns/put-back`` — restore it. A path changed again since the
  turn left it is reported and left alone.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from routes import deps
from routes.camel import CamelModel
from routes.deps import OPERATOR_ID
from services.home.checkpoints import ChangeStatus, Checkpoints, Turn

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
        raise HTTPException(status_code=404, detail="conversation not found")
    prompts = await deps.store(request).turn_prompt_ids(conversation_id, message_id)
    if not prompts:
        raise HTTPException(status_code=404, detail="message not found")
    return Turn(conversation_id, prompts[0])


async def _changed(request: Request, turn: Turn) -> dict[str, tuple[Path, list[TurnFileOut]]]:
    """Each project the turn changed: its folder, and the files."""
    checkpoints = deps.capabilities(request).get(Checkpoints)
    found: dict[str, tuple[Path, list[TurnFileOut]]] = {}
    for project_id, root in (await deps.projects(request).workspace_roots(OPERATOR_ID)).items():
        changes = await checkpoints.changes(turn, project_id, root)
        if changes:
            files = [TurnFileOut(path=c.path, status=c.status) for c in changes]
            found[project_id] = (root, files)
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
    names = {view.id: view.name for view in projects}
    return TurnChangesOut(
        projects=[
            TurnProjectOut(project_id=pid, name=names.get(pid, pid), files=files)
            for pid, (_, files) in changed.items()
        ]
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
        for project_id, (root, _) in (await _changed(request, turn)).items():
            report = await checkpoints.put_back(turn, project_id, root)
            reverted += len(report.reverted)
            skipped.extend(
                PutBackSkippedOut(project_id=project_id, path=path, reason=reason)
                for path, reason in report.skipped
            )
    finally:
        deps.release_conversation(request, conversation_id)
    return PutBackOut(reverted=reverted, skipped=skipped)
