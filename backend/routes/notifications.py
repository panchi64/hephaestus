"""The attention/notification surface — a durable record of what needs the operator's
notice, separate from the frozen per-run event stream (`runs/events/`), which dies
with its run. REST for backfill/read-state; its own SSE stream (the same framing as the
run transport — `id:` seq, flat JSON `data:`, ~15s keepalive comments, `Last-Event-ID`
resume) for live updates. Out-shapes are camelCase, like the app's other newer surfaces
(corpus/uploads).

*Whether* to notify — the emit policy of which run outcomes are noteworthy — is decided
by the callers that wire into `NotificationService.notify` (the engine's approval
parking, the run registry's terminal transitions, the approve/deny routes); this router
only exposes what the service already recorded.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from core.sse import parse_last_event_id, sse_stream
from models.notification import NotificationKind
from routes import deps
from routes.camel import CamelModel
from routes.deps import OPERATOR_ID
from services.notification_view import NotificationView
from services.notifications import NotificationEvent, private_waiting_row

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationOut(CamelModel):
    id: str
    kind: str
    title: str
    body: str | None = None
    conversation_id: str | None = None
    run_id: str | None = None
    created_at: datetime
    read_at: datetime | None = None
    resolved_at: datetime | None = None
    #: Its thread is in the Private area, so the client drops the row when the area locks.
    private: bool = False


class NotificationListOut(CamelModel):
    items: list[NotificationOut]
    unread_count: int


class NotificationStreamEnvelope(CamelModel):
    """The SSE `data:` payload: `{type, seq, ts, notification}`."""

    type: Literal["notification.created", "notification.updated", "notification.deleted"]
    seq: int
    ts: datetime
    notification: NotificationOut


class MarkReadIn(BaseModel):
    ids: list[str]


class MarkReadOut(CamelModel):
    updated: int


class DeleteOut(CamelModel):
    deleted: int


def _out(view: NotificationView) -> NotificationOut:
    return NotificationOut(
        id=view.id,
        kind=view.kind,
        title=view.title,
        body=view.body,
        conversation_id=view.conversation_id,
        run_id=view.run_id,
        created_at=view.created_at,
        read_at=view.read_at,
        resolved_at=view.resolved_at,
        private=view.private,
    )


_ENVELOPE_TYPES: dict[
    str, Literal["notification.created", "notification.updated", "notification.deleted"]
] = {
    "created": "notification.created",
    "updated": "notification.updated",
    "deleted": "notification.deleted",
}


def _envelope(event: NotificationEvent) -> NotificationStreamEnvelope:
    return NotificationStreamEnvelope(
        type=_ENVELOPE_TYPES[event.kind],
        seq=event.seq,
        ts=event.ts,
        notification=_out(event.notification),
    )


@router.get("", response_model=NotificationListOut)
async def list_notifications(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[datetime | None, Query()] = None,
    unread_only: Annotated[bool, Query()] = False,
) -> NotificationListOut:
    private = await deps.store(request).private_ids(OPERATOR_ID)
    items, unread_count = await deps.notifications(request).list_notifications(
        OPERATOR_ID,
        limit=limit,
        before=before,
        unread_only=unread_only,
        hidden=frozenset() if deps.private_visible(request) else private,
    )
    return NotificationListOut(
        items=[_out(replace(v, private=v.conversation_id in private)) for v in items],
        unread_count=unread_count,
    )


@router.post("/read", response_model=MarkReadOut)
async def mark_read(body: MarkReadIn, request: Request) -> MarkReadOut:
    updated = await deps.notifications(request).mark_read(
        OPERATOR_ID, body.ids, hidden=await deps.hidden_threads(request)
    )
    return MarkReadOut(updated=updated)


@router.post("/read_all", response_model=MarkReadOut)
async def mark_all_read(request: Request) -> MarkReadOut:
    updated = await deps.notifications(request).mark_all_read(
        OPERATOR_ID, hidden=await deps.hidden_threads(request)
    )
    return MarkReadOut(updated=updated)


@router.post("/unread", response_model=MarkReadOut)
async def mark_unread(body: MarkReadIn, request: Request) -> MarkReadOut:
    updated = await deps.notifications(request).mark_unread(
        OPERATOR_ID, body.ids, hidden=await deps.hidden_threads(request)
    )
    return MarkReadOut(updated=updated)


@router.post("/delete", response_model=DeleteOut)
async def delete_notifications(body: MarkReadIn, request: Request) -> DeleteOut:
    deleted = await deps.notifications(request).delete(
        OPERATOR_ID, body.ids, hidden=await deps.hidden_threads(request)
    )
    return DeleteOut(deleted=deleted)


@router.post("/clear_read", response_model=DeleteOut)
async def clear_read(request: Request) -> DeleteOut:
    deleted = await deps.notifications(request).delete_read(
        OPERATOR_ID, hidden=await deps.hidden_threads(request)
    )
    return DeleteOut(deleted=deleted)


def frame(event: NotificationEvent) -> str:
    """One notification as an SSE frame — the same framing the run transport emits, since
    the client parses both with one reader."""
    payload = _envelope(event).model_dump_json(by_alias=True)
    return f"id: {event.seq}\ndata: {payload}\n\n"


async def shown_events(request: Request, after: int) -> AsyncGenerator[NotificationEvent]:
    """The stream's events this caller may see, asked event by event. While the area is
    locked a private thread's are left out, and one row stands for all that wait on the
    operator."""
    area = deps.private_area(request)
    service = deps.notifications(request)
    #: The waiting row as this client last heard it.
    told: NotificationView | None | Literal["nothing yet"] = "nothing yet"
    async for event in service.subscribe(after):
        note = event.notification
        deleted = event.kind == "deleted"
        if deleted:
            note = _blank(note)
        elif not service.holds(note.id):
            continue  # replayed, and deleted since
        thread = event.notification.conversation_id
        private = thread is not None and await area.is_private(thread)
        if deps.private_visible(request):
            told = "nothing yet"
            yield replace(event, notification=replace(note, private=private))
            continue
        if not private:
            yield replace(event, notification=note)
        if note.kind != NotificationKind.APPROVAL_NEEDED or not (private or deleted):
            continue
        hidden = await deps.store(request).private_ids(OPERATOR_ID)
        row = service.private_waiting(OPERATOR_ID, hidden)
        if row != told:
            yield _waiting_event(event, row)
            told = row


def _blank(note: NotificationView) -> NotificationView:
    """A deleted notification as its removal is sent: which one it was, and nothing it said."""
    return replace(note, title="", body=None, conversation_id=None, run_id=None, task_id=None)


def _waiting_event(event: NotificationEvent, row: NotificationView | None) -> NotificationEvent:
    """The change to the waiting row that ``event`` made. ``created`` for an unread row: the
    client counts it once however often it is sent."""
    if row is None:
        return replace(
            event, kind="deleted", notification=private_waiting_row(OPERATOR_ID, event.ts)
        )
    return replace(event, kind="updated" if row.read_at else "created", notification=row)


@router.get("/stream")
async def stream_notifications(
    request: Request, last_event_id: Annotated[int | None, Query()] = None
):
    """SSE stream of `notification.created`/`updated`/`deleted`. Reconnect with
    `Last-Event-ID` to replay from the in-memory ring buffer (process-lifetime)."""
    after = parse_last_event_id(request.headers.get("last-event-id"), last_event_id)
    return sse_stream(lambda: shown_events(request, after), frame)
