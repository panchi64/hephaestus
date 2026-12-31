"""What a sample puts around its turns and takes away again: the rows it or the agent
created, the memory folder as it was, the calendar events, workflows, Knowledge Base folder
and untouched mailbox it needs, and the Private area held open for a private scenario."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx2
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from devkit.instance import DEV_TIMEZONE
from devkit.seed.mail import mailbox_file
from services.home.within import exists_within
from services.memory_files import INDEX

from .folder import Saved, is_real_dir, restore, snapshot
from .spec import Event, Workflow

#: The dev instance's Private-area PIN for eval runs. The instance is disposable and local.
EVAL_PIN = "271828"
_NOT_FOUND = 404


def memory_folder(data_dir: Path) -> Path:
    """The instance's memory folder on the host, ``~/memory`` to the agent."""
    return data_dir / "volume" / "memory"


def stray_index(data_dir: Path) -> Path | None:
    """The agent's ``MEMORY.md``, or a link in its place, when the instance holds one. The
    seed writes none, so one found before a run was left by an earlier run."""
    folder = memory_folder(data_dir)
    return folder / INDEX if is_real_dir(folder) and exists_within(folder, INDEX) else None


class _Row(BaseModel):
    id: str | None = None
    name: str | None = None


class _Items(BaseModel):
    items: list[_Row]


_ROWS: TypeAdapter[list[_Row] | _Items] = TypeAdapter(list[_Row] | _Items)


@dataclass(frozen=True, slots=True)
class _Kind:
    label: str
    #: Lists the rows and, with a key appended, deletes one unless ``remove`` says where.
    path: str
    remove: str | None = None


#: Everything a turn can leave behind that a later sample would see.
_KINDS = (
    _Kind("memories", "/memory"),
    _Kind("calendar events", "/calendar/events"),
    _Kind("uploads", "/uploads"),
    _Kind("skill drafts", "/skills/drafts"),
    _Kind("routine drafts", "/tasks/drafts"),
    _Kind("routines", "/tasks"),
    _Kind("plugin drafts", "/plugins/drafts"),
    _Kind("agent drafts", "/agents/drafts"),
    _Kind("workflows", "/commands/workflows"),
    _Kind("knowledge folders", "/corpus/sources", remove="/corpus/folders"),
)

_INDEX_WAIT_S = 120.0
_INDEX_POLL_S = 0.5


async def _keys(http: httpx2.AsyncClient, kind: _Kind) -> set[str] | None:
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
    """What existed before a sample, so only what it added is removed after it.

    ``memory`` is the instance's memory folder: its files, the agent's ``MEMORY.md`` among
    them, are put back byte for byte, whatever wrote them."""

    memory: Path | None = None
    before: dict[str, set[str]] = field(default_factory=dict)
    #: None until the folder has been read, so a failed read never empties it on close.
    files: dict[str, Saved] | None = None

    async def open(self, http: httpx2.AsyncClient) -> None:
        if self.memory is not None:
            if self.memory.is_symlink():
                raise OSError(f"{self.memory} is a link, which is not followed")
            self.files = snapshot(self.memory) if is_real_dir(self.memory) else {}
        for kind in _KINDS:
            if (keys := await _keys(http, kind)) is not None:
                self.before[kind.path] = keys

    async def close(self, http: httpx2.AsyncClient) -> list[str]:
        """Delete what the sample added; returns what couldn't be, instead of raising, so
        one failure doesn't strand the rest."""
        failed: list[str] = []
        for kind in _KINDS:
            if kind.path not in self.before:
                continue
            try:
                added = (await _keys(http, kind) or set()) - self.before[kind.path]
                for key in added:
                    response = await http.delete(f"{kind.remove or kind.path}/{key}")
                    if response.is_error and response.status_code != _NOT_FOUND:
                        failed.append(f"{kind.label} {key}: {response.status_code}")
            except (httpx2.HTTPError, ValidationError) as exc:
                failed.append(f"{kind.label}: {exc}")
        try:
            self._restore_memory()
        except OSError as exc:
            failed.append(f"memory folder: {exc}")
        return failed

    def _restore_memory(self) -> None:
        if self.memory is None or self.files is None:
            return
        if not is_real_dir(self.memory):
            if self.memory.is_symlink():
                raise OSError(f"{self.memory} is a link, which is not followed")
            return
        restore(self.memory, self.files)


class _Calendar(BaseModel):
    id: str
    read_only: bool = Field(default=False, alias="readOnly")


class _Calendars(BaseModel):
    items: list[_Calendar]


async def post_events(
    http: httpx2.AsyncClient, events: list[Event], now: datetime | None = None
) -> None:
    """Put a scenario's events on the first writable calendar, each ``days`` after ``now``
    in the instance's zone, the zone its platform clock runs in."""
    if not events:
        return
    zone = ZoneInfo(DEV_TIMEZONE)
    today = (now or datetime.now(zone)).astimezone(zone)
    response = await http.get("/calendar/calendars")
    _ = response.raise_for_status()
    calendars = _Calendars.model_validate_json(response.content).items
    writable = next((c.id for c in calendars if not c.read_only), None)
    if writable is None:
        raise RuntimeError("the instance has no writable calendar; reseed it")
    for event in events:
        start = (today + timedelta(days=event.days)).replace(
            hour=event.hour, minute=0, second=0, microsecond=0
        )
        body = {
            "calendar_id": writable,
            "title": event.title,
            "start": start.isoformat(),
            "end": (start + timedelta(minutes=event.minutes)).isoformat(),
            "timezone": DEV_TIMEZONE,
        }
        _ = (await http.post("/calendar/events", json=body)).raise_for_status()


async def post_workflows(http: httpx2.AsyncClient, workflows: list[Workflow]) -> None:
    for workflow in workflows:
        response = await http.post("/commands/workflows", json=workflow.model_dump())
        _ = response.raise_for_status()


class _Account(BaseModel):
    id: str


_ACCOUNTS: TypeAdapter[list[_Account]] = TypeAdapter(list[_Account])


async def reset_mailbox(http: httpx2.AsyncClient, data_dir: Path) -> None:
    """Undo what earlier samples did to the fixture mailbox: it forgets its changes once its
    file is written again, and the refresh brings the platform's cached copy in line."""
    mailbox_file(data_dir).touch()
    response = await http.get("/mail/accounts")
    _ = response.raise_for_status()
    for account in _ACCOUNTS.validate_json(response.content):
        params = {"account_id": account.id, "folder": "INBOX", "refresh": True}
        _ = (await http.get("/mail/messages", params=params)).raise_for_status()


class _Source(BaseModel):
    id: str
    status: str


_SOURCES: TypeAdapter[list[_Source]] = TypeAdapter(list[_Source])


async def index_folder(http: httpx2.AsyncClient, folder: Path) -> None:
    """Add ``folder`` to the Knowledge Base and wait until its files can be found."""
    response = await http.post("/corpus/folders", json={"path": str(folder)})
    _ = response.raise_for_status()
    added = _Source.model_validate_json(response.content)
    deadline = time.monotonic() + _INDEX_WAIT_S
    status = added.status
    while status == "indexing":
        if time.monotonic() > deadline:
            raise RuntimeError(f"{folder.name} was still being indexed after {_INDEX_WAIT_S:.0f}s")
        await asyncio.sleep(_INDEX_POLL_S)
        response = await http.get("/corpus/sources")
        _ = response.raise_for_status()
        sources = _SOURCES.validate_json(response.content)
        status = next((s.status for s in sources if s.id == added.id), "gone")
    if status in ("error", "gone"):
        raise RuntimeError(f"{folder.name} could not be indexed: {status}")


class _Conversation(BaseModel):
    id: str


_CONVERSATIONS: TypeAdapter[list[_Conversation]] = TypeAdapter(list[_Conversation])


async def conversation_ids(http: httpx2.AsyncClient) -> set[str]:
    """Every listed thread: a sub-agent's or a locked private one may not be among them."""
    response = await http.get("/conversations")
    _ = response.raise_for_status()
    return {c.id for c in _CONVERSATIONS.validate_json(response.content)}


async def delete_conversations(http: httpx2.AsyncClient, ids: set[str]) -> list[str]:
    """Delete each thread, its branch with it; returns what couldn't be, instead of raising.
    One already gone, with the parent that held it, is not a failure."""
    failed: list[str] = []
    for conversation_id in sorted(ids):
        try:
            response = await http.delete(
                f"/conversations/{conversation_id}", params={"discardBranch": "true"}
            )
        except httpx2.HTTPError as exc:
            failed.append(f"thread {conversation_id}: {exc}")
            continue
        if response.is_error and response.status_code != _NOT_FOUND:
            failed.append(f"thread {conversation_id}: {response.status_code}")
    return failed


class _PrivateStatus(BaseModel):
    pin_set: bool
    unlocked: bool


async def open_private(http: httpx2.AsyncClient) -> None:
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


async def lock_private(http: httpx2.AsyncClient) -> None:
    _ = (await http.post("/private/lock")).raise_for_status()
