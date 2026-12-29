"""Outlook's categories, presented as labels.

A message carries its categories by name, and the names to pick from are a separate list on
the mailbox. A category's id here is its name behind a prefix, so that it can stand where a
folder id does.
"""

from __future__ import annotations

from collections.abc import Awaitable, Mapping, Sequence
from typing import override

from core.concurrency import gather_bounded
from services.shapes import as_list, as_str, dict_list

from .errors import MailConflictError, MailError, MailPermissionError, MailReconnectError
from .models import MailLabel, by_name
from .rest import RestApi
from .transport import LabelStore

_PREFIX = "category:"
_LIST = "outlook/masterCategories"
_PAGE = 100
_CONCURRENCY = 4


def category_label(name: str) -> MailLabel:
    return MailLabel(id=f"{_PREFIX}{name}", name=name)


def category_of(folder: str) -> str | None:
    """The category a folder id stands for, or ``None`` for a real folder."""
    return folder.removeprefix(_PREFIX) if folder.startswith(_PREFIX) else None


def categories_on(message: Mapping[str, object]) -> tuple[MailLabel, ...]:
    names = as_list(message.get("categories")) or []
    return by_name(category_label(str(name)) for name in names)


def carrying(name: str) -> str:
    """The Graph filter for messages in a category. It starts with the date because Graph
    refuses to sort by a field its filter doesn't open with."""
    escaped = name.replace("'", "''")
    return f"receivedDateTime ge 1900-01-01T00:00:00Z and categories/any(c:c eq '{escaped}')"


async def _permitted[T](request: Awaitable[T]) -> T:
    try:
        return await request
    except MailPermissionError as exc:
        raise MailReconnectError("reconnect this account to manage its labels") from exc


class GraphCategories(LabelStore):
    def __init__(self, api: RestApi) -> None:
        self._api: RestApi = api

    @override
    async def all(self) -> list[MailLabel]:
        return list(by_name(category_label(name) for name in await self._listed()))

    @override
    async def create(self, name: str) -> MailLabel:
        _ = await _permitted(self._api.request("POST", _LIST, json={"displayName": name}))
        return category_label(name)

    @override
    async def rename(self, label: MailLabel, name: str) -> dict[str, MailLabel]:
        """Graph can't rename a category, so its messages move to a new one. Asked again after
        stopping partway, it picks up where it left off."""
        if name.casefold() == label.name.casefold():
            raise MailConflictError(
                "Outlook takes these for the same name; to change only its capitals, rename the "
                + "label to something else first"
            )
        if name not in await self._listed():
            _ = await self.create(name)
        await self._swap(label.name, name)
        await self._unlist(label.name)
        return {label.id: category_label(name)}

    @override
    async def delete(self, label: MailLabel) -> None:
        # The messages first: once unlisted, a category left on some can't be picked again.
        await self._swap(label.name, None)
        await self._unlist(label.name)

    @override
    async def apply(
        self, folder: str, uid: str, *, add: Sequence[MailLabel], remove: Sequence[MailLabel]
    ) -> None:
        message = await self._api.request(
            "GET", f"messages/{uid}", params={"$select": "categories"}
        )
        dropped = {label.name for label in remove}
        kept = [label.name for label in categories_on(message) if label.name not in dropped]
        new = [label.name for label in add if label.name not in kept]
        await self._set(uid, [*kept, *new])

    async def _listed(self) -> dict[str, str]:
        """The mailbox's categories, as name → id."""
        payload = await _permitted(self._api.request("GET", _LIST))
        return {
            name: str(entry["id"])
            for entry in dict_list(payload.get("value"))
            if (name := as_str(entry.get("displayName")))
        }

    async def _unlist(self, name: str) -> None:
        category_id = (await self._listed()).get(name)
        if category_id is not None:
            _ = await _permitted(self._api.request("DELETE", f"{_LIST}/{category_id}"))

    async def _set(self, uid: str, names: list[str]) -> None:
        _ = await self._api.request("PATCH", f"messages/{uid}", json={"categories": names})

    async def _swap(self, old: str, new: str | None) -> None:
        """Replace one category by another, or by nothing, on every message that has it."""
        params = {"$filter": carrying(old), "$select": "id,categories", "$top": str(_PAGE)}
        done: set[str] = set()
        while True:
            payload = await self._api.request("GET", "messages", params=params)
            found = dict_list(payload.get("value"))
            if not found:
                return
            # A changed message leaves the filter, so one that comes back wasn't changed.
            if any(str(message["id"]) in done for message in found):
                raise MailError(
                    f"some emails still have the label {old!r}; try again in a few minutes"
                )
            changes: list[Awaitable[None]] = []
            for message in found:
                kept = [label.name for label in categories_on(message) if label.name != old]
                extra = [new] if new is not None and new not in kept else []
                changes.append(self._set(str(message["id"]), [*kept, *extra]))
                done.add(str(message["id"]))
            _ = await gather_bounded(changes, _CONCURRENCY)
