"""Agents as files: the published ones written to ``~/agents``, and the drafts the agent
writes in ``~/drafts/agents/<name>.md``, in the ``.claude/agents`` file format.

Publishing a draft is the operator's act: it replaces the stored agent of the same name or
adds one, publishes it, and removes the draft.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from core.exceptions import AgentValidationError, NotFoundError
from services.agents.definition import AgentDefinition
from services.agents.files import (
    AgentFileError,
    AgentNameError,
    parse_agent_file,
    render_agent_file,
)
from services.agents.store import AgentStore
from services.draft_review import (
    DraftReview,
    ReviewField,
    discard_published,
    ordered,
    require_digest,
    text_digest,
)
from services.library import FileDrafts, LibraryFolders, LibraryWriter, sync_files

#: An agent file's size limit, the import route's.
AGENT_FILE_MAX_BYTES = 64_000


@dataclass(frozen=True, slots=True)
class AgentDraft:
    """One draft file: its name, and its description or why it can't be published."""

    name: str
    description: str | None
    problem: str | None


class AgentDrafts:
    """The agent drafts in the drafts folder."""

    def __init__(self, folders: LibraryFolders) -> None:
        self._files: FileDrafts = FileDrafts(
            folders.drafts, "agents", max_bytes=AGENT_FILE_MAX_BYTES
        )

    def list(self) -> list[AgentDraft]:
        drafts: list[AgentDraft] = []
        for name in self._files.names():
            try:
                agent = parse_draft(name, self._files.read(name))
            except (NotFoundError, AgentValidationError) as exc:
                drafts.append(AgentDraft(name, None, str(exc)))
                continue
            drafts.append(AgentDraft(name, agent.description, None))
        return drafts

    def read(self, name: str) -> str:
        return self._files.read(name)

    def discard(self, name: str) -> None:
        self._files.discard(name)


def parse_draft(name: str, text: str) -> AgentDefinition:
    """The draft's agent, which must be named as its file is: the operator publishes what
    the list showed them, and nothing else.

    Raises:
        AgentValidationError: the file is no agent definition, or names another.
    """
    try:
        parsed = parse_agent_file(text, name=name, clip=False)
    except (AgentFileError, AgentNameError) as exc:
        raise AgentValidationError("file", str(exc)) from None
    if parsed.name != name:
        raise AgentValidationError("name", f"the file names {parsed.name!r}, but it is {name}.md")
    return parsed


def review_agent_draft(drafts: AgentDrafts, name: str) -> DraftReview:
    """The draft ``name`` as the operator reviews it before publishing.

    Raises:
        NotFoundError: there is no such draft.
        AgentValidationError: it is no usable agent definition.
    """
    text = drafts.read(name)
    agent = parse_draft(name, text)
    fields = [
        ReviewField("Description", agent.description),
        ReviewField("Model", agent.model or "the thread's model"),
        ReviewField("Workspace", agent.workspace),
    ]
    if agent.tools.allow is None:
        fields.append(ReviewField("Tools", "every tool", risky=True))
    else:
        fields.append(ReviewField("Tools", tuple(sorted(agent.tools.allow))))
    if agent.tools.deny:
        fields.append(ReviewField("Denied tools", tuple(sorted(agent.tools.deny))))
    if agent.permission_ceiling is not None:
        fields.append(ReviewField("Permission ceiling", agent.permission_ceiling, risky=True))
    if agent.can_delegate:
        fields.append(ReviewField("Delegates", "may hand work to other agents", risky=True))
    return DraftReview(name, text_digest(name, text), ordered(fields), agent.instructions)


async def publish_agent_draft(
    store: AgentStore, drafts: AgentDrafts, owner_id: str, name: str, digest: str
) -> AgentDefinition:
    """Publish the draft ``name``, replacing a stored agent of the same name, and remove it.

    Raises:
        StaleDraftError: the draft is no longer the one reviewed under ``digest``.
        AgentValidationError: the draft isn't a usable agent definition.
    """
    text = await asyncio.to_thread(drafts.read, name)
    require_digest(name, text_digest(name, text), digest)
    parsed = parse_draft(name, text)
    existing = await store.get_by_name(owner_id, parsed.name)
    if existing is not None and existing.id is not None:
        saved = await store.replace_document(owner_id, existing.id, text)
    else:
        saved = await store.import_file(owner_id, text, filename=f"{name}.md")
    assert saved.id is not None
    published = await store.set_published(owner_id, saved.id, True)
    await discard_published(drafts.discard, name)
    return published


def agent_library(root: Path, store: AgentStore) -> LibraryWriter:
    """Keeps ``root`` holding each published stored agent as ``<name>.md``."""

    async def write(owner_id: str) -> None:
        agents = await store.list(owner_id, published_only=True)
        files = {f"{a.name}.md": render_agent_file(a).encode() for a in agents}
        await asyncio.to_thread(sync_files, root, files)

    return LibraryWriter("agents", write)
