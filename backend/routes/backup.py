"""Backup & restore (`BACKUP-1..2`).

The export answers with the file itself, and import takes it back as a multipart upload. A
browser can't hold a large backup as one string, so neither side ever treats it as JSON. The
recovery passphrase travels only in a request body, never in a URL or a header.

A wrong backup secret answers **400**, never 401/423: those two codes mean *the session*
failed app-wide (the frontend client clears the token on either), and mistyping a recovery
passphrase is not that.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from typing import BinaryIO

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile

from core.auth import via_api_token
from core.vault import VaultLocked
from models.conversation import Conversation
from models.memory import Memory
from routes import deps
from routes.camel import CamelModel
from routes.deps import OPERATOR_ID
from routes.http import content_disposition
from services.backup import (
    MAX_FILE_BYTES,
    TOO_LARGE,
    BackupFormatError,
    BackupImportReport,
    BackupManifest,
    BackupManifestItem,
    BackupPayloadError,
    BackupSecretError,
    BackupService,
    BackupTooLargeError,
    ImportAftercare,
    SealedFile,
    not_included,
)

router = APIRouter(prefix="/backup", tags=["backup"])

#: What a form adds around the file: its boundaries, the passphrase, the group names.
FORM_MARGIN_BYTES = 1024 * 1024

#: How long an export waits for the turns still queued to be stored.
WRITE_OUT_TIMEOUT_S = 60.0

#: Whether this host would take the exported file back.
OPENS_HERE_HEADER = "X-Backup-Opens-Here"
#: The memory a host needs to restore it, in bytes.
MEMORY_NEEDED_HEADER = "X-Backup-Memory-Needed"
#: Whether an answer was under way, and so isn't in the file.
ANSWERING_HEADER = "X-Backup-Answering"


class ManifestItemOut(BaseModel):
    name: str
    count: int
    # Total bytes, for a group whose files have sizes.
    size: int | None = None


class ManifestOut(CamelModel):
    created_at: datetime
    items: list[ManifestItemOut]


class ContentsOut(CamelModel):
    """What an export would contain if taken right now: the groups that actually exist
    (discovered from the models, never a hardcoded menu) and how much each holds. Private
    threads and uploads are exported but in no figure here, locked or not."""

    sections: list[str]
    items: list[ManifestItemOut]
    # What stays behind whatever is chosen, in the operator's words.
    not_included: list[str]
    # The largest file an import takes. The page checks it, since a browser reports a
    # refused upload as a dropped connection.
    max_file_bytes: int


class ExportIn(BaseModel):
    # The operator's recovery secret. Not stored anywhere: lose it and the file is
    # unrecoverable, which is the point of it being separate from the login password.
    secret: str = Field(min_length=1)
    include: list[str] | None = None


class ImportOut(CamelModel):
    imported: dict[str, int]
    # Already here, so left alone.
    skipped: dict[str, int]
    # In the file but not restorable.
    failed: dict[str, int]
    # Private threads or uploads weren't restorable. Never a count.
    private_failed: bool
    # A sub-agent's thread couldn't be added under a thread that is already here.
    sub_agents_failed: bool
    # Tables the file carried that this build doesn't have.
    unknown: list[str]
    # Groups whose rows carried columns this build doesn't have.
    partly_read: list[str]
    # Files that were in the ordinary library here and are now private.
    moved_to_private: int
    # Restored ordinary threads no longer attach a file that is private here.
    released_private: bool


def _item_out(item: BackupManifestItem) -> ManifestItemOut:
    return ManifestItemOut(name=item.name, count=item.count, size=item.size)


def _manifest_out(manifest: BackupManifest) -> ManifestOut:
    return ManifestOut(
        created_at=manifest.created_at, items=[_item_out(item) for item in manifest.items]
    )


@router.get("/manifest", response_model=ManifestOut | None)
async def last_backup(request: Request) -> ManifestOut | None:
    """The last export the operator took, or null if they never have."""
    manifest = await deps.backup(request).last_manifest(OPERATOR_ID)
    return _manifest_out(manifest) if manifest else None


@router.get("/contents", response_model=ContentsOut)
async def backup_contents(request: Request) -> ContentsOut:
    service = deps.backup(request)
    try:
        items = await service.counts(OPERATOR_ID)
    except VaultLocked:
        raise HTTPException(status_code=409, detail="the app is locked") from None
    return ContentsOut(
        sections=list(service.sections()),
        items=[_item_out(i) for i in items],
        not_included=not_included(),
        max_file_bytes=MAX_FILE_BYTES,
    )


@router.post("/export", response_class=StreamingResponse)
async def export_backup(body: ExportIn, request: Request) -> StreamingResponse:
    """The backup file itself. It is finished before the first byte is sent, so a failure is
    an ordinary error answer and never a file cut short. A group that can hold private rows is
    refused while the Private area is locked, whether or not it holds any.

    What the page tells the operator about the file travels in headers: private rows weigh in
    its size, so none of it may land in the manifest, which is readable while locked."""
    service = deps.backup(request)
    private_open = deps.private_visible(request)
    if private_open:
        deps.private_area(request).touch()
    answering = _answering(request, body.include)
    try:
        await _write_out(request, body.include)
        file, manifest = await service.export(
            OPERATOR_ID, body.secret, include=body.include, private_open=private_open
        )
    except VaultLocked:
        # Nothing can be read out to export while the app itself is locked.
        raise HTTPException(status_code=409, detail="the app is locked") from None
    except BackupTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    return StreamingResponse(
        sent(service, file, manifest),
        media_type="application/json",
        headers={
            "Content-Disposition": content_disposition(
                f"hephaestus-backup-{manifest.created_at:%Y-%m-%d}.json", inline=False
            ),
            "Content-Length": str(file.size),
            "Cache-Control": "no-store",
            OPENS_HERE_HEADER: _flag(file.opens_here),
            MEMORY_NEEDED_HEADER: str(file.memory_needed),
            ANSWERING_HEADER: _flag(answering or _answering(request, body.include)),
            "Access-Control-Expose-Headers": ", ".join(
                (OPENS_HERE_HEADER, MEMORY_NEEDED_HEADER, ANSWERING_HEADER)
            ),
        },
    )


def _flag(value: bool) -> str:
    return "true" if value else "false"


def _wants(include: list[str] | None, model: type[Conversation] | type[Memory]) -> bool:
    return include is None or model.__backup__.section in include


def _answering(request: Request, include: list[str] | None) -> bool:
    """Whether an answer is under way in a wanted thread: it is stored only once it ends."""
    return _wants(include, Conversation) and any(
        run.conversation_id is not None and not run.is_terminal
        for run in deps.registry(request).list(OPERATOR_ID)
    )


async def _write_out(request: Request, include: list[str] | None) -> None:
    """Bring the database up to what the app already shows, since an export reads only that:
    turns wait in a queue, and memory files are indexed when next read."""
    if not deps.vault(request).is_unlocked:
        raise VaultLocked("the app is locked")
    if _wants(include, Conversation):
        try:
            await asyncio.wait_for(deps.store(request).written(), WRITE_OUT_TIMEOUT_S)
        except TimeoutError:
            raise HTTPException(
                status_code=503,
                detail="The newest messages are still being saved. Try again in a minute.",
            ) from None
    if _wants(include, Memory):
        await deps.memory(request).sync(OPERATOR_ID)


async def sent(
    service: BackupService, file: SealedFile, manifest: BackupManifest
) -> AsyncIterator[bytes]:
    """The file's chunks, recording the export once all but the last few bytes are away: a
    download dropped before that never becomes the last export, and one that completes finds
    it already recorded."""
    for chunk in file.chunks():
        if chunk is file.tail:
            await service.record_export(OPERATOR_ID, manifest)
        yield chunk


def _refuse_oversized(request: Request) -> None:
    """Answer before the body is read: parsing a form writes the whole upload to disk."""
    length = request.headers.get("content-length", "")
    if not length.isdigit():
        raise HTTPException(status_code=411, detail="The upload doesn't say how large it is.")
    if int(length) > MAX_FILE_BYTES + FORM_MARGIN_BYTES:
        raise HTTPException(status_code=413, detail=TOO_LARGE)


async def _require_private_open(request: Request) -> None:
    """Refuse an import while a PIN is set and the Private area is locked: what it reports and
    what it skips could say what the area holds. With no PIN there is nothing to open, and a
    new host has to be able to restore."""
    area = deps.private_area(request)
    if (await area.status(OPERATOR_ID)).pin_set:
        area.require_visible(True, by_operator=not via_api_token(request.state))


@router.post("/import", response_model=ImportOut)
async def import_backup(request: Request) -> ImportOut:
    """Merge a backup file, sent as a multipart form: ``file``, ``secret`` and any number of
    ``include``. The form is read by hand so its size and the PIN are checked first."""
    await _require_private_open(request)
    _refuse_oversized(request)
    async with request.form(max_files=1) as form:
        file, secret = form.get("file"), form.get("secret")
        if not isinstance(file, UploadFile):
            raise HTTPException(status_code=422, detail="Choose a backup file.")
        if not isinstance(secret, str) or not secret:
            raise HTTPException(status_code=422, detail="Enter the recovery passphrase.")
        include = [name for name in form.getlist("include") if isinstance(name, str)]
        return await _merged(request, file.file, secret, include or None)


async def _merged(
    request: Request, source: BinaryIO, secret: str, include: list[str] | None
) -> ImportOut:
    aftercare = ImportAftercare(
        conversations=deps.store(request),
        uploads=deps.uploads(request),
        upload_index=deps.app_state(request).corpus_uploads,
        reindexer=deps.embedding_reindexer(request),
    )
    report = BackupImportReport()
    try:
        try:
            _ = await deps.backup(request).import_backup(
                OPERATOR_ID, secret, source, include=include, report=report
            )
        finally:
            # Also after a failure: the next import skips the rows this one wrote.
            await aftercare.settle(OPERATOR_ID, report)
    except BackupSecretError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except BackupTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from None
    except (BackupFormatError, BackupPayloadError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except VaultLocked:
        raise HTTPException(status_code=409, detail="the app is locked") from None
    return ImportOut(
        imported=report.imported,
        skipped=report.skipped,
        failed=report.failed,
        private_failed=report.private_failed,
        sub_agents_failed=report.sub_agents_failed,
        unknown=list(report.unknown),
        partly_read=list(report.unread),
        moved_to_private=report.moved_to_private,
        released_private=report.released_private,
    )
