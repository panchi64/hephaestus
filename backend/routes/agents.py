"""Agents surface — every agent the operator can run, and the ones they write.

Built-in and project agents are listed read-only beside the stored ones, each with an id:
a stored agent's row id, or ``builtin:<name>`` / ``project:<name>``. Publishing is its own
endpoint because it is the boundary between a draft and instructions the model acts under.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel

from core.exceptions import (
    AgentValidationError,
    DegradedCapabilityError,
    gone,
)
from prompts.voice import CLASSES
from routes import deps
from routes.camel import CamelModel
from routes.deps import OPERATOR_ID
from routes.draft_review import DraftReviewOut, PublishDraftIn, review_out
from routes.revisions import add_revision_routes
from services.agent_models import ModelPin
from services.agents import BUILTIN, AgentDefinition, ToolAccess, project_agents
from services.agents.definition import (
    DEFAULT_AGENT,
    DEFAULT_CLASS,
    ROOT_CLASS,
    UNASSIGNABLE_CLASSES,
    AgentSource,
    WorkspacePolicy,
)
from services.agents.drafts import publish_agent_draft, review_agent_draft
from services.agents.files import render_agent_file
from services.draft_review import replacing
from services.permissions import PermissionLevel

router = APIRouter(prefix="/agents", tags=["agents"])
add_revision_routes(router, deps.agent_store)

_IMPORT_MAX_BYTES = 64 * 1024

_READ_ONLY_SOURCES: frozenset[str] = frozenset({"builtin", "project", "plugin"})


class AgentOut(BaseModel):
    id: str
    name: str
    description: str
    agent_class: str
    instructions: str
    endpoint_id: str | None
    model: str | None
    #: Null offers every tool.
    tools: list[str] | None
    deny_tools: list[str]
    permission_ceiling: str | None
    workspace: WorkspacePolicy
    can_delegate: bool
    max_depth: int | None
    max_requests: int | None
    #: Whether other agents may delegate to it.
    delegable: bool
    #: Whether it is on the launch roster now: delegable, published and not shadowed.
    launchable: bool
    #: Tools without which delegating to it is refused.
    required: list[str]
    source: AgentSource
    published: bool
    #: Whether its name resolves to this definition rather than to one that shadows it.
    active: bool
    editable: bool


class AgentClassOut(BaseModel):
    key: str
    display: str
    role: str
    #: Callsign stems; empty for a class whose agents are never addressed by one.
    callsigns: list[str]
    #: Whether an agent the operator writes may take it; the built-ins may hold the rest.
    assignable: bool
    #: The class of the agent the operator talks to, at the root of every tree.
    root: bool


class AgentClasses(BaseModel):
    classes: list[AgentClassOut]
    #: The installation's delegation depth limit, for an agent that sets none.
    max_depth: int
    #: The class a new agent gets when it names none.
    default_class: str


class AgentWrite(BaseModel):
    name: str | None = None
    description: str | None = None
    agent_class: str | None = None
    instructions: str | None = None
    endpoint_id: str | None = None
    model: str | None = None
    tools: list[str] | None = None
    deny_tools: list[str] | None = None
    permission_ceiling: PermissionLevel | None = None
    workspace: WorkspacePolicy | None = None
    can_delegate: bool | None = None
    max_depth: int | None = None
    max_requests: int | None = None


@router.get("", response_model=list[AgentOut])
async def list_agents(request: Request, project_id: str | None = None) -> list[AgentOut]:
    """Every agent: built-ins, the project's (when ``project_id`` names one), and stored
    agents including drafts."""
    root = await deps.composer_root(request, project_id, None)
    stored = await deps.agent_store(request).list(OPERATOR_ID)
    declared = project_agents(root) if root is not None else ()
    catalog = deps.agents(request)
    contributed = await catalog.contributed(OPERATOR_ID)
    effective = await catalog.agents(OPERATOR_ID, project_root=root)
    unrowed = await catalog.pinned(OPERATOR_ID, (*BUILTIN, *declared, *contributed))
    return [_out(agent, active=effective.get(agent.name) == agent) for agent in (*unrowed, *stored)]


class AgentDraftOut(CamelModel):
    """An agent the agent drafted in ``~/drafts/agents``, waiting for the operator."""

    name: str
    description: str | None
    problem: str | None


@router.get("/drafts", response_model=list[AgentDraftOut])
async def list_agent_drafts(request: Request) -> list[AgentDraftOut]:
    drafts = await asyncio.to_thread(deps.agent_drafts(request).list)
    return [
        AgentDraftOut(name=d.name, description=d.description, problem=d.problem) for d in drafts
    ]


@router.get("/drafts/{name}", response_model=DraftReviewOut)
async def review_agent_draft_route(request: Request, name: str) -> DraftReviewOut:
    try:
        review = await asyncio.to_thread(review_agent_draft, deps.agent_drafts(request), name)
    except AgentValidationError as exc:
        raise _invalid(exc) from None
    existing = await deps.agent_store(request).get_by_name(OPERATOR_ID, name)
    return review_out(replacing(review, f"the agent {name!r}" if existing else None))


@router.post("/drafts/{name}/publish", response_model=AgentOut)
async def publish_agent_draft_route(request: Request, name: str, body: PublishDraftIn) -> AgentOut:
    """Publish what the agent drafted, replacing the stored agent of the same name. The
    operator's act: until now no launch or thread could run it."""
    try:
        agent = await publish_agent_draft(
            deps.agent_store(request), deps.agent_drafts(request), OPERATOR_ID, name, body.digest
        )
    except AgentValidationError as exc:
        raise _invalid(exc) from None
    return await _resolved(request, agent)


@router.delete("/drafts/{name}", status_code=204)
async def discard_agent_draft(request: Request, name: str) -> None:
    await asyncio.to_thread(deps.agent_drafts(request).discard, name)


@router.get("/classes", response_model=AgentClasses)
async def list_agent_classes(request: Request) -> AgentClasses:
    """Every agent class in hierarchy order, Talos first."""
    return AgentClasses(
        classes=[
            AgentClassOut(
                key=spec.key,
                display=spec.display,
                role=spec.role,
                callsigns=list(spec.callsigns),
                assignable=spec.key not in UNASSIGNABLE_CLASSES,
                root=spec.key == ROOT_CLASS,
            )
            for spec in CLASSES.values()
        ],
        max_depth=deps.settings(request).agent_max_depth,
        default_class=DEFAULT_CLASS,
    )


@router.get("/{agent_id}", response_model=AgentOut)
async def get_agent(request: Request, agent_id: str, project_id: str | None = None) -> AgentOut:
    root = await deps.composer_root(request, project_id, None)
    effective = await deps.agents(request).agents(OPERATOR_ID, project_root=root)
    agent = await _find(request, agent_id, root)
    return _out(agent, active=effective.get(agent.name) == agent)


class AgentDocument(BaseModel):
    """An agent as its whole file: frontmatter and instructions."""

    content: str


@router.get("/{agent_id}/document", response_model=AgentDocument)
async def get_agent_document(
    request: Request, agent_id: str, project_id: str | None = None
) -> AgentDocument:
    root = await deps.composer_root(request, project_id, None)
    return AgentDocument(content=render_agent_file(await _find(request, agent_id, root)))


@router.put("/{agent_id}/document", response_model=AgentOut)
async def put_agent_document(request: Request, agent_id: str, body: AgentDocument) -> AgentOut:
    """Rewrite a stored agent from its edited file, validated as an import would be."""
    try:
        agent = await deps.agent_store(request).replace_document(
            OPERATOR_ID, agent_id, body.content
        )
    except AgentValidationError as exc:
        raise _invalid(exc) from None
    return await _resolved(request, agent)


@router.get("/{agent_id}/export")
async def export_agent(request: Request, agent_id: str, project_id: str | None = None) -> Response:
    """The agent as a `.claude/agents` file, which a project or another installation reads."""
    root = await deps.composer_root(request, project_id, None)
    agent = await _find(request, agent_id, root)
    return Response(
        content=render_agent_file(agent),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{agent.name}.md"'},
    )


@router.post("/import", response_model=AgentOut, status_code=201)
async def import_agent(request: Request, file: Annotated[UploadFile, File()]) -> AgentOut:
    """Import an agent file as a draft."""
    content = await file.read(_IMPORT_MAX_BYTES + 1)
    if not content:
        raise HTTPException(status_code=422, detail="That file is empty.")
    if len(content) > _IMPORT_MAX_BYTES:
        raise HTTPException(status_code=413, detail="That agent file is over the 64 KB limit.")
    try:
        text = content.decode("utf-8")
        agent = await deps.agent_store(request).import_file(
            OPERATOR_ID, text, filename=file.filename or "agent.md"
        )
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail="An agent file has to be UTF-8 text.") from None
    except AgentValidationError as exc:
        raise _invalid(exc) from None
    return await _resolved(request, agent)


@router.post("", response_model=AgentOut, status_code=201)
async def create_agent(request: Request, body: AgentWrite) -> AgentOut:
    try:
        agent = await deps.agent_store(request).create(OPERATOR_ID, _values(body))
    except AgentValidationError as exc:
        raise _invalid(exc) from None
    return await _resolved(request, agent)


@router.patch("/{agent_id}", response_model=AgentOut)
async def update_agent(request: Request, agent_id: str, body: AgentWrite) -> AgentOut:
    store = deps.agent_store(request)
    current = await store.get(OPERATOR_ID, agent_id)
    try:
        agent = await store.update(OPERATOR_ID, agent_id, _values(body, current))
    except AgentValidationError as exc:
        raise _invalid(exc) from None
    return await _resolved(request, agent)


@router.post("/{agent_id}/publish", response_model=AgentOut)
async def publish_agent(request: Request, agent_id: str) -> AgentOut:
    agent = await deps.agent_store(request).set_published(OPERATOR_ID, agent_id, True)
    return await _resolved(request, agent)


@router.post("/{agent_id}/unpublish", response_model=AgentOut)
async def unpublish_agent(request: Request, agent_id: str) -> AgentOut:
    agent = await deps.agent_store(request).set_published(OPERATOR_ID, agent_id, False)
    return await _resolved(request, agent)


@router.delete("/{agent_id}", status_code=204)
async def delete_agent(request: Request, agent_id: str) -> None:
    await deps.agent_store(request).delete(OPERATOR_ID, agent_id)


@router.put("/{agent_id}/model", response_model=AgentOut)
async def set_agent_model(
    request: Request, agent_id: str, body: ModelPin, project_id: str | None = None
) -> AgentOut:
    """Pin the model any agent runs on, read-only ones included; both fields null clear it.
    A stored agent keeps its pin on its row, the rest in the operator's settings. The
    default agent runs on the chat model and can't be pinned."""
    root = await deps.composer_root(request, project_id, None)
    agent = await _find(request, agent_id, root)
    if agent.name == DEFAULT_AGENT:
        raise HTTPException(
            status_code=422, detail="Talos runs on the Chat model. Change that instead."
        )
    if not body.empty:
        try:
            specs = await deps.models(request).resolve_specs(
                "main",
                owner_id=OPERATOR_ID,
                override_endpoint_id=body.endpoint_id,
                override_model=body.model,
            )
        except DegradedCapabilityError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Stored with the model it resolved to, so a pin always names the model it runs.
        if body.endpoint_id is not None and body.model is None:
            body = ModelPin(endpoint_id=body.endpoint_id, model=specs[0].model)
    if agent.source in _READ_ONLY_SOURCES:
        await deps.agent_models(request).set_pin(OPERATOR_ID, f"{agent.source}:{agent.name}", body)
        agent = await _find(request, agent_id, root)
    else:
        try:
            agent = await deps.agent_store(request).update(
                OPERATOR_ID, agent_id, {"endpoint_id": body.endpoint_id, "model": body.model}
            )
        except AgentValidationError as exc:
            raise _invalid(exc) from None
    effective = await deps.agents(request).agents(OPERATOR_ID, project_root=root)
    return _out(agent, active=effective.get(agent.name) == agent)


async def _find(request: Request, agent_id: str, root: Path | None) -> AgentDefinition:
    source, _, name = agent_id.partition(":")
    if source == "builtin":
        agent = next((a for a in BUILTIN if a.name == name), None)
    elif source == "project":
        agent = next((a for a in project_agents(root) if a.name == name), None) if root else None
    elif source == "plugin":
        contributed = await deps.agents(request).contributed(OPERATOR_ID)
        agent = next((a for a in contributed if a.name == name), None)
    else:
        agent = await deps.agent_store(request).get(OPERATOR_ID, agent_id)
    if agent is None:
        raise gone("agent")
    (pinned,) = await deps.agents(request).pinned(OPERATOR_ID, (agent,))
    return pinned


async def _resolved(request: Request, agent: AgentDefinition) -> AgentOut:
    effective = await deps.agents(request).agents(OPERATOR_ID)
    return _out(agent, active=effective.get(agent.name) == agent)


def _values(body: AgentWrite, current: AgentDefinition | None = None) -> dict[str, object]:
    """The fields the body sets, as the store's values. An explicit null clears a field."""
    sent: dict[str, object] = body.model_dump(exclude_unset=True)
    tools_sent = "tools" in sent
    deny_sent = "deny_tools" in sent
    _ = sent.pop("tools", None)
    _ = sent.pop("deny_tools", None)
    if tools_sent or deny_sent:
        base = current.tools if current is not None else ToolAccess()
        allow = (
            base.allow
            if not tools_sent
            else (None if body.tools is None else frozenset(body.tools))
        )
        deny = base.deny if not deny_sent else frozenset(body.deny_tools or ())
        sent["tools"] = ToolAccess(allow=allow, deny=deny)
    return sent


def _out(agent: AgentDefinition, *, active: bool) -> AgentOut:
    return AgentOut(
        id=agent.id or f"{agent.source}:{agent.name}",
        name=agent.name,
        description=agent.description,
        agent_class=agent.agent_class,
        instructions=agent.instructions,
        endpoint_id=agent.endpoint_id,
        model=agent.model,
        tools=None if agent.tools.allow is None else sorted(agent.tools.allow),
        deny_tools=sorted(agent.tools.deny),
        permission_ceiling=agent.permission_ceiling,
        workspace=agent.workspace,
        can_delegate=agent.can_delegate,
        max_depth=agent.max_depth,
        max_requests=agent.max_requests,
        delegable=agent.delegable,
        launchable=agent.delegable and agent.published and active,
        required=sorted(agent.required),
        source=agent.source,
        published=agent.published,
        active=active,
        editable=agent.source not in _READ_ONLY_SOURCES,
    )


def _invalid(exc: AgentValidationError) -> HTTPException:
    return HTTPException(status_code=422, detail={"field": exc.field, "message": str(exc)})
