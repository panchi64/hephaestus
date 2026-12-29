"""The operator's own labels on an account and on an email.

A label's id travels in the query, since for some services it is a name and can hold a slash.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Request
from pydantic import BaseModel

from core.exceptions import NotFoundError, gone
from routes import deps
from routes.camel import CamelModel
from routes.deps import OPERATOR_ID

from .routes import LabelOut, fail
from .services import MailError
from .services.labels import MailLabels

router = APIRouter(prefix="/mail", tags=["mail"])


class LabelListOut(CamelModel):
    labels: list[LabelOut]
    # False where the mail service has no labels at all.
    supported: bool
    # Why they can't be managed, where the service does have them.
    blocked: str | None


class LabelName(BaseModel):
    name: str


class LabelChange(BaseModel):
    add: list[str] = []
    remove: list[str] = []


@asynccontextmanager
async def _reported(missing: str) -> AsyncGenerator[None]:
    try:
        yield
    except NotFoundError:
        raise gone(missing) from None
    except MailError as exc:
        raise fail(exc) from exc


@router.get("/accounts/{account_id}/labels", response_model=LabelListOut)
async def list_labels(account_id: str, request: Request) -> LabelListOut:
    async with _reported("mail account"):
        found = await deps.service(request, MailLabels).all(OPERATOR_ID, account_id)
    return LabelListOut(
        labels=[LabelOut(id=label.id, name=label.name) for label in found.labels],
        supported=found.supported,
        blocked=found.blocked,
    )


@router.post("/accounts/{account_id}/labels", status_code=201, response_model=LabelOut)
async def create_label(account_id: str, body: LabelName, request: Request) -> LabelOut:
    async with _reported("mail account"):
        made = await deps.service(request, MailLabels).create(OPERATOR_ID, account_id, body.name)
    return LabelOut(id=made.id, name=made.name)


@router.patch("/accounts/{account_id}/labels", response_model=dict[str, LabelOut])
async def rename_label(
    account_id: str, label_id: str, body: LabelName, request: Request
) -> dict[str, LabelOut]:
    """Every label that changed, by its old id: the ones nested under it change along, and for
    some services an id is a name."""
    async with _reported("label"):
        renamed = await deps.service(request, MailLabels).rename(
            OPERATOR_ID, account_id, label_id, body.name
        )
    return {old: LabelOut(id=label.id, name=label.name) for old, label in renamed.items()}


@router.delete("/accounts/{account_id}/labels", status_code=204)
async def delete_label(account_id: str, label_id: str, request: Request) -> None:
    async with _reported("label"):
        await deps.service(request, MailLabels).delete(OPERATOR_ID, account_id, label_id)


@router.patch("/messages/{message_id}/labels", status_code=204)
async def change_labels(message_id: str, body: LabelChange, request: Request) -> None:
    async with _reported("message or label"):
        await deps.service(request, MailLabels).change(
            OPERATOR_ID, message_id, add=body.add, remove=body.remove
        )
