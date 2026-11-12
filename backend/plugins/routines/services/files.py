"""Routines as files: each routine written to ``~/routines``, and the drafts the agent
writes in ``~/drafts/routines/<name>.md`` for the operator to publish.

A routine file is frontmatter, then the prompt::

    ---
    title: Morning summary
    schedule: cron 0 8 * * 1-5 Europe/Madrid
    agent: researcher
    notify: true
    pre-authorized: [web_search, web_fetch]
    ---
    Summarize what changed overnight in …

A published routine's file also carries its ``id`` and ``status``. A draft that keeps the
``id`` of the file it was copied from rewrites that routine when published; without one it
adds a routine. Publishing is the operator's approval, so a published routine fires.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import TypeAdapter, ValidationError

from core.exceptions import NotFoundError, RoutineValidationError
from core.frontmatter import FrontmatterError, split_frontmatter
from models.calendar import DEFAULT_TIMEZONE
from services.draft_review import (
    DraftReview,
    ReviewField,
    discard_published,
    ordered,
    replacing,
    require_digest,
    text_digest,
)
from services.library import FileDrafts, LibraryFolders, LibraryWriter, sync_files

from .schedule import Schedule, format_schedule, parse_schedule
from .store import Routine, RoutineStore

#: A routine file's size limit.
ROUTINE_FILE_MAX_BYTES = 64_000
_SLUG = re.compile(r"[^a-z0-9]+")
_NAMES = TypeAdapter(list[str])


def render_routine(routine: Routine) -> str:
    """``routine`` as the file the agent reads in ``~/routines``."""
    status = "draft" if not routine.approved else "enabled" if routine.enabled else "disabled"
    front: dict[str, object] = {
        "id": routine.id,
        "title": routine.title,
        "schedule": format_schedule(routine.schedule),
        "status": status,
    }
    if routine.agent_name:
        front["agent"] = routine.agent_name
    if routine.output == "notification":
        front["notify"] = True
    if routine.pre_authorized:
        front["pre-authorized"] = list(routine.pre_authorized)
    dumped = yaml.safe_dump(front, sort_keys=False, allow_unicode=True, default_flow_style=False)
    return f"---\n{dumped}---\n\n{routine.prompt}\n"


@dataclass(frozen=True, slots=True)
class RoutineDraftText:
    """A routine draft read into the store's values, and the routine it rewrites."""

    values: dict[str, object]
    schedule: Schedule
    pre_authorized: tuple[str, ...]
    routine_id: str | None


def parse_routine_draft(text: str) -> RoutineDraftText:
    """A draft's values for :meth:`RoutineStore.create` or ``update``.

    Raises:
        RoutineValidationError: it lacks a title, schedule or prompt, or a field is malformed.
    """
    try:
        fields, body = split_frontmatter(text)
    except FrontmatterError as exc:
        raise RoutineValidationError("file", str(exc)) from None
    title = _text(fields, "title")
    schedule = _text(fields, "schedule")
    prompt = body.strip()
    if not prompt:
        raise RoutineValidationError("prompt", "the body is the routine's prompt")
    try:
        names = _NAMES.validate_python(fields.get("pre-authorized") or [])
    except ValidationError:
        raise RoutineValidationError(
            "pre_authorized", "pre-authorized is a list of tool names"
        ) from None
    agent = fields.get("agent")
    routine_id = fields.get("id")
    parsed_schedule = parse_schedule(schedule, DEFAULT_TIMEZONE)
    values: dict[str, object] = {
        "title": title,
        "prompt": prompt,
        "schedule": parsed_schedule,
        "agent_name": str(agent) if agent else None,
        "output": "notification" if fields.get("notify") is True else "chat",
        "pre_authorized": tuple(names),
    }
    return RoutineDraftText(
        values, parsed_schedule, tuple(names), str(routine_id) if routine_id else None
    )


@dataclass(frozen=True, slots=True)
class RoutineDraft:
    """One draft file: its name, and its title or why it can't be published."""

    name: str
    description: str | None
    problem: str | None


class RoutineDrafts:
    """The routine drafts in the drafts folder."""

    def __init__(self, folders: LibraryFolders) -> None:
        self._files: FileDrafts = FileDrafts(
            folders.drafts, "routines", max_bytes=ROUTINE_FILE_MAX_BYTES
        )

    def list(self) -> list[RoutineDraft]:
        drafts: list[RoutineDraft] = []
        for name in self._files.names():
            try:
                parsed = parse_routine_draft(self._files.read(name))
            except (NotFoundError, RoutineValidationError) as exc:
                drafts.append(RoutineDraft(name, None, str(exc)))
                continue
            summary = f"{parsed.values['title']} · {format_schedule(parsed.schedule)}"
            if parsed.routine_id is not None:
                summary += f" · rewrites routine {parsed.routine_id}"
            drafts.append(RoutineDraft(name, summary, None))
        return drafts

    def read(self, name: str) -> str:
        return self._files.read(name)

    def discard(self, name: str) -> None:
        self._files.discard(name)


async def review_routine_draft(
    store: RoutineStore, drafts: RoutineDrafts, owner_id: str, name: str
) -> DraftReview:
    """The draft ``name`` as the operator reviews it before publishing, naming the routine
    it rewrites by its title.

    Raises:
        NotFoundError: there is no such draft.
        RoutineValidationError: it is no valid routine.
    """
    text = await asyncio.to_thread(drafts.read, name)
    parsed = parse_routine_draft(text)
    values = parsed.values
    fields = [
        ReviewField("Title", str(values["title"])),
        ReviewField("Schedule", format_schedule(parsed.schedule)),
        ReviewField("Agent", str(values["agent_name"] or "the default agent")),
        ReviewField("Output", str(values["output"])),
    ]
    if parsed.pre_authorized:
        fields.append(ReviewField("Runs without asking", parsed.pre_authorized, risky=True))
    review = DraftReview(name, text_digest(name, text), ordered(fields), str(values["prompt"]))
    if parsed.routine_id is None:
        return review
    try:
        replaced = (await store.get(owner_id, parsed.routine_id)).title
    except NotFoundError:
        replaced = f"routine {parsed.routine_id}, which doesn't exist"
    return replacing(review, replaced)


async def publish_routine_draft(
    store: RoutineStore,
    drafts: RoutineDrafts,
    owner_id: str,
    name: str,
    digest: str,
    vet: Callable[[RoutineDraftText], Awaitable[None]] | None = None,
) -> Routine:
    """Publish the draft ``name`` as an approved routine, rewriting the routine whose ``id``
    it carries or adding one, and remove the draft.

    Args:
        store: Where the routine is published.
        drafts: The drafts folder holding ``name``.
        owner_id: Whose routine it is.
        name: The draft's name.
        digest: The digest of the draft the operator reviewed.
        vet: Awaited on the parsed draft before anything is written; the draft is read once,
            so what it checks is what is published even if the agent rewrites the file.

    Raises:
        StaleDraftError: the draft is no longer the one reviewed under ``digest``.
        RoutineValidationError: the draft is no valid routine.
        NotFoundError: it names a routine ``id`` that doesn't exist.
    """
    text = await asyncio.to_thread(drafts.read, name)
    require_digest(name, text_digest(name, text), digest)
    parsed = parse_routine_draft(text)
    if vet is not None:
        await vet(parsed)
    if parsed.routine_id is not None:
        routine = await store.update(owner_id, parsed.routine_id, parsed.values, approved=True)
    else:
        routine = await store.create(owner_id, parsed.values, approved=True)
    await discard_published(drafts.discard, name)
    return routine


def routine_library(root: Path, store: RoutineStore) -> LibraryWriter:
    """Keeps ``root`` holding each routine as ``<title>.md``."""

    async def write(owner_id: str) -> None:
        files: dict[str, bytes] = {}
        for routine in await store.list(owner_id):
            stem = _SLUG.sub("-", routine.title.lower()).strip("-")[:60] or "routine"
            name = f"{stem}.md"
            n = 2
            while name in files:
                name = f"{stem}-{n}.md"
                n += 1
            files[name] = render_routine(routine).encode()
        await asyncio.to_thread(sync_files, root, files)

    return LibraryWriter("routines", write)


def _text(fields: Mapping[str, object], key: str) -> str:
    value = str(fields.get(key) or "").strip()
    if not value:
        raise RoutineValidationError(key, f"a routine needs a {key}")
    return value
