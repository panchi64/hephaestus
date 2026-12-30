"""The folders the operator adds to a thread from its composer.

Mounted under ``/operator``, a prefix no API-token scope claims (``core/api_scopes.py``): a
folder is any path on the operator's machine, so only their own session may hand one over.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from core.exceptions import InvalidInputError, NotFoundError, gone
from core.workspace_envelope import NOTICE_TAG, envelope
from routes import deps
from routes.camel import CamelModel
from routes.deps import OPERATOR_ID
from runs.stop import StopCause
from services.home.paths import Place
from services.home.thread_folders import FOLDER_NOTICE, FolderView, ThreadFolders
from services.subagents import SubtreeStopper

router = APIRouter(prefix="/operator", tags=["folders"], dependencies=[Depends(deps.private_gate)])

_STOP_WAIT_S = 20.0


class FolderAdd(CamelModel):
    path: str
    writable: bool = True


class FolderCheck(CamelModel):
    path: str
    #: The folders already chosen for the same new thread, and the project it is filed under.
    beside: list[FolderAdd] = []
    project_id: str | None = None


class CheckedFolder(CamelModel):
    #: The folder with its links resolved, which is what a thread is given.
    path: str
    name: str
    #: Another folder of the thread already covers it.
    covered: bool = False


class FolderAccess(CamelModel):
    writable: bool


class FolderOut(CamelModel):
    project_id: str
    path: str
    name: str
    writable: bool


class FoldersOut(CamelModel):
    folders: list[FolderOut]
    #: False when a folder the thread already had covers the one asked for.
    changed: bool = True


def folders_of(request: Request) -> ThreadFolders:
    return deps.capabilities(request).get(ThreadFolders)


async def filed_folder(request: Request, project_id: str | None) -> list[tuple[Path, bool]]:
    """What a thread filed under ``project_id`` has without any added folder."""
    if project_id is None:
        return []
    return [(await deps.projects(request).root_path(OPERATOR_ID, project_id), True)]


def _out(view: FolderView) -> FolderOut:
    return FolderOut(
        project_id=view.project_id,
        path=str(view.root),
        name=view.root.name,
        writable=view.writable,
    )


async def _listing(request: Request, conversation_id: str, *, changed: bool = True) -> FoldersOut:
    views = await folders_of(request).list(OPERATOR_ID, conversation_id)
    return FoldersOut(folders=[_out(view) for view in views], changed=changed)


async def _require_thread(request: Request, conversation_id: str) -> None:
    if not await deps.store(request).exists(conversation_id, OPERATOR_ID):
        raise gone("thread")


@router.post("/folders/check", response_model=CheckedFolder)
async def check_folder(request: Request, body: FolderCheck) -> CheckedFolder:
    """Whether a new thread may be given a folder beside those already chosen for it, by its
    place alone; its contents are never read."""
    project_id = body.project_id or await deps.active_project(request)
    held = await filed_folder(request, project_id)
    folders = folders_of(request)
    beside = [(folder.path, folder.writable) for folder in body.beside]
    try:
        resolved = folders.check(body.path)
        covered = str(resolved) in {path for path, _ in beside} or (
            resolved not in folders.vet([*beside, (body.path, True)], held)
        )
    except InvalidInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return CheckedFolder(path=str(resolved), name=resolved.name, covered=covered)


@router.get("/conversations/{conversation_id}/folders", response_model=FoldersOut)
async def list_folders(request: Request, conversation_id: str) -> FoldersOut:
    await _require_thread(request, conversation_id)
    return await _listing(request, conversation_id)


@router.post("/conversations/{conversation_id}/folders", response_model=FoldersOut)
async def add_folder(request: Request, conversation_id: str, body: FolderAdd) -> FoldersOut:
    """Give the thread a folder. A turn already running has it from its next step."""
    await _require_thread(request, conversation_id)
    store = deps.store(request)
    binding = await store.binding(conversation_id)
    if binding.spawned:
        raise HTTPException(
            status_code=409, detail="Add the folder to the thread that started this agent."
        )
    if binding.worktree:
        raise HTTPException(
            status_code=409,
            detail="A thread working in a worktree can't take another folder. "
            + "Start a new thread for it.",
        )
    held = await filed_folder(request, binding.project_id)
    folders = folders_of(request)
    before = {view.project_id for view in await folders.list(OPERATOR_ID, conversation_id)}
    try:
        changed = await folders.attach(
            OPERATOR_ID,
            conversation_id,
            body.path,
            writable=body.writable,
            private=bool(await store.private_among([conversation_id])),
            held=held,
        )
    except InvalidInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for view in await folders.list(OPERATOR_ID, conversation_id):
        if view.project_id not in before:
            _tell_running_turn(request, conversation_id, view)
    return await _listing(request, conversation_id, changed=changed)


def _tell_running_turn(request: Request, conversation_id: str, view: FolderView) -> None:
    """Name the folder to a turn whose prompt was written without it. A thread at rest reads
    it in its next prompt, and a notice would start a turn."""
    registry = deps.registry(request)
    if registry.active_run_for(conversation_id, OPERATOR_ID) is None:
        return
    access = "You may change it" if view.writable else "It is read only"
    text = envelope(
        NOTICE_TAG,
        "the operator added a folder to this conversation.",
        f"{view.root.name!r} is at {Place('projects', view.slug).path}. {access}. These are "
        + "their real files and changes can't be put back, so delete or overwrite one only "
        + "when they asked for that.",
        kind=FOLDER_NOTICE,
    )
    _ = registry.inbox(conversation_id, OPERATOR_ID).enqueue(
        text, source="system", notice=FOLDER_NOTICE
    )


@asynccontextmanager
async def _at_rest(request: Request, conversation_id: str, *, stop: bool) -> AsyncGenerator[None]:
    """Hold the thread with nothing of it running, its agents included. What runs is refused
    with a 409, or stopped as the Stop button does it when ``stop`` says so."""
    await deps.after_restore(request)
    registry = deps.registry(request)
    records = deps.subagent_records(request)
    below = await records.descendants(conversation_id, OPERATOR_ID) if records is not None else []
    threads = [conversation_id, *(row.child_conversation_id for row in below)]
    live = [run for t in threads if (run := registry.active_run_for(t, OPERATOR_ID)) is not None]
    if live and not stop:
        raise HTTPException(
            status_code=409, detail="Talos is working in this thread. Stop it first."
        )
    if live:
        _ = registry.inbox(conversation_id, OPERATOR_ID).stop()
        own = registry.active_run_for(conversation_id, OPERATOR_ID)
        if own is not None:
            _ = await registry.cancel(own.id, cause=StopCause.operator)
        stopper = deps.capabilities(request).get_optional(SubtreeStopper)
        if stopper is not None:
            _ = await stopper.stop_below(OPERATOR_ID, conversation_id)
        tasks = {run.task for run in live if run.task is not None and not run.task.done()}
        if tasks:
            _, stuck = await asyncio.wait(tasks, timeout=_STOP_WAIT_S)
            if stuck:
                raise HTTPException(
                    status_code=409, detail="Talos is still stopping. Try again in a moment."
                )
    deps.claim_conversation(request, conversation_id)
    try:
        yield
    finally:
        deps.release_conversation(request, conversation_id)


async def _end_machine(request: Request, conversation_id: str) -> None:
    """Delete the thread's machines, which hold the folder as it was; the next command boots
    one without it."""
    machines = deps.machines(request)
    if machines is not None:
        await machines.purge(conversation_id)


@router.patch("/conversations/{conversation_id}/folders/{project_id}", response_model=FoldersOut)
async def set_folder_access(
    request: Request,
    conversation_id: str,
    project_id: str,
    body: FolderAccess,
    stop: bool = False,
) -> FoldersOut:
    """Lowering a folder to read only needs the thread at rest, or ``stop`` to stop it."""
    await _require_thread(request, conversation_id)
    folders = folders_of(request)
    try:
        if body.writable:
            await folders.set_writable(OPERATOR_ID, conversation_id, project_id, True)
        else:
            async with _at_rest(request, conversation_id, stop=stop):
                await folders.set_writable(OPERATOR_ID, conversation_id, project_id, False)
                await _end_machine(request, conversation_id)
    except NotFoundError as exc:
        raise gone("folder") from exc
    return await _listing(request, conversation_id)


@router.delete("/conversations/{conversation_id}/folders/{project_id}", response_model=FoldersOut)
async def remove_folder(
    request: Request, conversation_id: str, project_id: str, stop: bool = False
) -> FoldersOut:
    """Needs the thread at rest, or ``stop`` to stop it and its agents first."""
    await _require_thread(request, conversation_id)
    try:
        async with _at_rest(request, conversation_id, stop=stop):
            await folders_of(request).detach(OPERATOR_ID, conversation_id, project_id)
            await _end_machine(request, conversation_id)
    except NotFoundError as exc:
        raise gone("folder") from exc
    return await _listing(request, conversation_id)
