"""The operator's own Gmail labels, over the REST API."""

from __future__ import annotations

from collections.abc import Sequence
from typing import override

from services.shapes import dict_list

from .errors import MailConflictError
from .models import MailLabel, by_name
from .rest import RestApi
from .transport import LabelStore


class GmailLabels(LabelStore):
    def __init__(self, api: RestApi) -> None:
        self._api: RestApi = api

    @override
    async def all(self) -> list[MailLabel]:
        payload = await self._api.request("GET", "labels")
        return list(
            by_name(
                MailLabel(id=str(label["id"]), name=str(label.get("name") or label["id"]))
                for label in dict_list(payload.get("labels"))
                if label.get("type") == "user"
            )
        )

    @override
    async def create(self, name: str) -> MailLabel:
        made = await self._api.request("POST", "labels", json={"name": name})
        return MailLabel(id=str(made["id"]), name=str(made.get("name") or name))

    @override
    async def rename(self, label: MailLabel, name: str) -> dict[str, MailLabel]:
        # Gmail nests by name alone, so the ones under this label would be left behind. They go
        # first: until the label itself is renamed, asking again finishes the rest.
        labels = await self.all()
        nested = [other for other in labels if other.name.startswith(f"{label.name}/")]
        renamed = {
            old.id: MailLabel(id=old.id, name=name + old.name[len(label.name) :])
            for old in (*nested, label)
        }
        taken = {other.name.casefold() for other in labels if other.id not in renamed}
        clash = next((new for new in renamed.values() if new.name.casefold() in taken), None)
        if clash is not None:
            raise MailConflictError(f"there is already a label named {clash.name!r}")
        for new in renamed.values():
            _ = await self._api.request("PATCH", f"labels/{new.id}", json={"name": new.name})
        return renamed

    @override
    async def delete(self, label: MailLabel) -> None:
        _ = await self._api.request("DELETE", f"labels/{label.id}")

    @override
    async def apply(
        self, folder: str, uid: str, *, add: Sequence[MailLabel], remove: Sequence[MailLabel]
    ) -> None:
        _ = await self._api.request(
            "POST",
            f"messages/{uid}/modify",
            json={
                "addLabelIds": [label.id for label in add],
                "removeLabelIds": [label.id for label in remove],
            },
        )
