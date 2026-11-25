"""What a sample puts around its turns and takes away again: the rows it or the agent
created, and the Private area held open for a private scenario."""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

#: The dev instance's Private-area PIN for eval runs. The instance is disposable and local.
EVAL_PIN = "271828"
_NOT_FOUND = 404


class _Row(BaseModel):
    id: str | None = None
    name: str | None = None


class _Items(BaseModel):
    items: list[_Row]


_ROWS: TypeAdapter[list[_Row] | _Items] = TypeAdapter(list[_Row] | _Items)


@dataclass(frozen=True, slots=True)
class _Kind:
    label: str
    #: Lists the rows and, with a key appended, deletes one.
    path: str


#: Everything a turn can leave behind that a later sample would see.
_KINDS = (
    _Kind("memories", "/memory"),
    _Kind("calendar events", "/calendar/events"),
    _Kind("uploads", "/uploads"),
    _Kind("skill drafts", "/skills/drafts"),
    _Kind("routine drafts", "/tasks/drafts"),
    _Kind("routines", "/tasks"),
)


async def _keys(http: httpx.AsyncClient, kind: _Kind) -> set[str] | None:
    """The kind's row keys, or None when the instance doesn't serve it (a plugin off)."""
    response = await http.get(kind.path)
    if response.status_code == _NOT_FOUND:
        return None
    _ = response.raise_for_status()
    found = _ROWS.validate_json(response.content)
    rows = found.items if isinstance(found, _Items) else found
    return {key for row in rows if (key := row.id or row.name)}


@dataclass(slots=True)
class Ledger:
    """What existed before a sample, so only what it added is removed after it."""

    before: dict[str, set[str]] = field(default_factory=dict)

    async def open(self, http: httpx.AsyncClient) -> None:
        for kind in _KINDS:
            if (keys := await _keys(http, kind)) is not None:
                self.before[kind.path] = keys

    async def close(self, http: httpx.AsyncClient) -> list[str]:
        """Delete what the sample added; returns what couldn't be, instead of raising, so
        one failure doesn't strand the rest."""
        failed: list[str] = []
        for kind in _KINDS:
            if kind.path not in self.before:
                continue
            try:
                added = (await _keys(http, kind) or set()) - self.before[kind.path]
                for key in added:
                    response = await http.delete(f"{kind.path}/{key}")
                    if response.is_error and response.status_code != _NOT_FOUND:
                        failed.append(f"{kind.label} {key}: {response.status_code}")
            except (httpx.HTTPError, ValidationError) as exc:
                failed.append(f"{kind.label}: {exc}")
        return failed


class _PrivateStatus(BaseModel):
    pin_set: bool
    unlocked: bool


async def open_private(http: httpx.AsyncClient) -> None:
    """Open the Private area with the eval's PIN, setting it on an instance that has none."""
    response = await http.get("/private/status")
    _ = response.raise_for_status()
    status = _PrivateStatus.model_validate_json(response.content)
    if status.unlocked:
        return
    path = "/private/unlock" if status.pin_set else "/private/pin"
    opened = await http.post(path, json={"pin": EVAL_PIN})
    if opened.is_error:
        raise RuntimeError(
            f"the Private area didn't open ({opened.status_code}): the instance has a PIN "
            + "the eval didn't set; reseed it"
        )


async def lock_private(http: httpx.AsyncClient) -> None:
    _ = (await http.post("/private/lock")).raise_for_status()
