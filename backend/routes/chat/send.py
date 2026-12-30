"""The turn-starting routes: send a message, regenerate an answer, edit a request.

All three create a Run and return its id; the client streams it from ``/runs/{id}/events``.
Regenerate and edit differ from a send only in how the store repositions the active leaf
first; the launch is identical (``submit_turn``).
"""

from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from agent.injections import LEDGER
from core.auth import via_api_token
from core.exceptions import InvalidInputError, NotFoundError, gone
from models.notification import NotificationKind
from routes import deps
from routes.changes import rewind_files
from routes.chat.schemas import (
    ChatCreate,
    ChatCreated,
    ChatQueued,
    EditCreate,
    RegenerateCreate,
)
from routes.chat.submit import resolve_models, submit_turn, thread_agent, thread_models
from routes.chat.turn import resolve_choice
from routes.deps import OPERATOR_ID
from routes.thread_folders import filed_folder, folders_of
from runs import ConversationBusyError, RunRegistry, TurnPayload
from services.agents import DEFAULT_AGENT
from services.agents.thread import thread_choice
from services.conversations import ConversationBinding, ConversationStore
from services.turn_stamps import still_named

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])

_after_restore = deps.after_restore


async def _rewind_reporting(
    request: Request, conversation_id: str, message_id: str, preview_token: str
) -> None:
    """Rewind the files before a regenerate or edit. A file that could not be written does
    not stop the turn; the operator is told which."""
    plan = await rewind_files(request, conversation_id, message_id, preview_token)
    if not plan.failed:
        return
    paths = ", ".join(failure.path for failure in plan.failed)
    try:
        _ = await deps.notifications(request).notify(
            OPERATOR_ID,
            NotificationKind.SYSTEM,
            "Some files could not be put back",
            body=f"The rewind could not write: {paths}",
            conversation_id=conversation_id,
        )
    except Exception:
        logger.exception("chat: failed to report a partial rewind")


async def _validate_attachments(request: Request, attachment_ids: list[str]) -> None:
    """Every attached id must name an upload the operator owns; foreign or unknown ids get a
    404 rather than being silently dropped at run time. A private file is unknown to a
    caller who may not see the Private area, since sending it in an ordinary chat would
    make it ordinary."""
    if not attachment_ids:
        return
    store = deps.uploads(request)
    # One decrypt-free query for the whole list, not a thread hop per id.
    owned = await store.owned_ids(OPERATOR_ID, attachment_ids)
    if not deps.private_visible(request):
        owned -= await store.private_among(OPERATOR_ID, attachment_ids)
    for upload_id in attachment_ids:
        if upload_id not in owned:
            raise gone("attachment")


def _enqueue(
    registry: RunRegistry, conversation_id: str, body: ChatCreate, plugin: str | None
) -> ChatQueued:
    """Queue a send into a busy conversation's inbox; never refused. A plain message joins
    the running turn at its next model request; one with attachments, file references or a
    command waits to open its own turn through the prelude. Synchronous, so nothing drains
    between the lookup and the enqueue.

    A command is queued unexpanded, since the operator can edit a queued message and an
    expansion would be text they never wrote. A turn item keeps its picked model, level and
    agent. A ``plugin``'s post travels as the operator's, which they allowed, with the
    plugin as its sender so it reaches the model as the plugin's words."""
    payload = (
        TurnPayload(
            attachment_ids=tuple(body.attachment_ids),
            file_refs=tuple(body.file_refs),
            command=body.command.model_dump_json() if body.command else None,
            endpoint_id=body.endpoint_id,
            model=body.model,
            permission_level=body.permission_level,
            agent=body.agent,
            effort=body.effort,
        )
        if body.attachment_ids or body.command or body.file_refs
        else None
    )
    inbox = registry.inbox(conversation_id, OPERATOR_ID)
    # After a Stop the operator's new word leads what waited behind the Stop.
    operators = plugin is None
    message = inbox.enqueue(
        body.prompt, payload=payload, sender=plugin, ahead=operators and inbox.waiting_for_operator
    )
    # The operator acting again clears a Stop's hold, or this would wait forever behind it.
    # A plugin's post is not the operator acting, even one they always allow.
    if operators:
        inbox.resume()
    run = registry.active_run_for(conversation_id, OPERATOR_ID)
    if operators and run is not None:
        registry.promote(run)
    return ChatQueued(
        run_id=run.id if run is not None else None,
        conversation_id=conversation_id,
        queued_message_id=message.id,
    )


async def _queued_after_losing(
    request: Request,
    registry: RunRegistry,
    conversation_id: str,
    body: ChatCreate,
    plugin: str | None,
) -> ChatQueued:
    """A turn started on the thread under this send's claim, so the send joins its inbox
    instead of being refused."""
    queued = _enqueue(registry, conversation_id, body, plugin)
    await _retire_stop_marker(deps.store(request), conversation_id, body)
    return queued


def _resumed(request: Request, conversation_id: str) -> None:
    """The operator started a turn, so what waited since they stopped one flows again. Called
    after submit and before the first request, which then takes the inbox behind their message."""
    deps.registry(request).inbox(conversation_id, OPERATOR_ID).resume()


async def _retire_stop_marker(
    store: ConversationStore, conversation_id: str, body: ChatCreate
) -> None:
    """Clear the stop marker this turn resumes, if it says it resumes one.

    Best-effort and loose about which marker: the store resolves an unrecognized id to the
    newest stop, since a live client names an unpersisted turn by its optimistic id. A stale
    client may thus retire a newer stop, losing a marker but never a turn; the resume runs
    regardless."""
    if body.continues_message_id is None:
        return
    _ = await store.clear_blocked_reason(conversation_id, body.continues_message_id)


async def _validate_new_thread_binding(request: Request, body: ChatCreate) -> None:
    """404 a thread filed under a nonexistent project before anything is created; a silent
    unfiled thread would put the work where the operator won't look."""
    if body.project_id is None:
        return
    try:
        _ = await deps.projects(request).get(OPERATOR_ID, body.project_id)
    except NotFoundError:
        raise gone("project") from None


async def _vet_folders(
    request: Request, body: ChatCreate, project_id: str | None
) -> list[tuple[Path, bool]]:
    """Refuse a new thread's folders before it is created, so none is left behind empty.
    Returns the folders it has without them."""
    if not body.folders:
        return []
    if via_api_token(request.state) or body.ephemeral:
        raise HTTPException(status_code=403, detail="Folders can't be added here.")
    held = await filed_folder(request, project_id)
    try:
        _ = folders_of(request).vet([(f.path, f.writable) for f in body.folders], held)
    except InvalidInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return held


@router.post("", status_code=202, response_model=ChatCreated | ChatQueued)
async def create_chat(body: ChatCreate, request: Request) -> ChatCreated | ChatQueued:
    return await send_chat(body, request)


async def send_chat(
    body: ChatCreate, request: Request, *, plugin: str | None = None
) -> ChatCreated | ChatQueued:
    """Start a turn on ``body``, or queue it behind the thread's running one.

    ``plugin`` names the plugin window that posted it, which the operator allowed; the
    route never sets it, so no API client can claim a post is a plugin's."""
    if not body.prompt.strip() and not body.attachment_ids:
        raise HTTPException(status_code=422, detail="Write a message first.")
    await _validate_attachments(request, body.attachment_ids)
    if body.conversation_id is None:
        await _validate_new_thread_binding(request, body)
        if body.private:
            await deps.private_area(request).require_writable(OPERATOR_ID)

    store = deps.store(request)
    agent_name = None if body.agent == DEFAULT_AGENT else body.agent
    stored: ConversationBinding | None = None
    held: list[tuple[Path, bool]] = []
    if body.conversation_id is not None:
        # An unknown id must not silently spawn orphan messages.
        if not await store.exists(body.conversation_id, OPERATOR_ID):
            raise gone("thread")
        await deps.require_private_open(request, body.conversation_id)
        await _after_restore(request)
        binding = stored = await store.binding(body.conversation_id)
        if body.agent is not None:
            binding = replace(binding, agent_name=agent_name)
    else:
        # Explicit `project_id`, else the active project, else unfiled. A filed thread may
        # write that project's folder; a throwaway compare pane writes only its own scratch.
        project_id = body.project_id or await deps.active_project(request)
        binding = ConversationBinding(
            project_id=None if body.ephemeral else project_id,
            agent_name=agent_name,
        )
        held = await _vet_folders(request, body, binding.project_id)
    applied = await thread_agent(request, binding, body.conversation_id)
    if agent_name is not None and applied.agent.name != agent_name:
        raise HTTPException(
            status_code=422, detail=f"There's no published agent named {agent_name!r}."
        )

    # Before creating, so a model failure leaves no empty orphan conversation. An existing
    # thread keeps its own choice (a sub-agent's launch model) unless this send picks one.
    unpicked = body.endpoint_id is None and body.model is None
    if body.conversation_id is not None and body.agent is None and unpicked:
        models = await resolve_choice(deps.models(request), thread_choice(binding, applied.agent))
    else:
        models = await resolve_models(request, body.endpoint_id, body.model, agent=applied.agent)

    if body.conversation_id is not None:
        conversation_id = body.conversation_id
        if body.reshow_context:
            LEDGER.forget(conversation_id)
    else:
        conversation_id = await store.create_conversation(
            OPERATOR_ID,
            ephemeral=body.ephemeral,
            permission=body.permission_level,
            project_id=binding.project_id,
            agent_name=agent_name,
            private=body.private and not body.ephemeral,
        )
        for folder in body.folders:
            _ = await folders_of(request).attach(
                OPERATOR_ID,
                conversation_id,
                folder.path,
                writable=folder.writable,
                private=body.private,
                held=held,
            )

    # Claimed before the remaining awaits and the `submit`: a live-run check alone leaves a
    # gap a concurrent regenerate/edit/delete could occupy without registering a run. A new
    # conversation's id is unknown to others, so this always succeeds for it.
    #
    # A busy conversation queues the send into the inbox; whatever holds the thread takes it next.
    registry = deps.registry(request)
    if plugin is not None and registry.inbox(conversation_id, OPERATOR_ID).waiting_for_operator:
        # After a Stop nothing flows until the operator acts; a plugin's post waits too.
        return _enqueue(registry, conversation_id, body, plugin)
    try:
        registry.claim(conversation_id, OPERATOR_ID)
    except ConversationBusyError:
        return await _queued_after_losing(request, registry, conversation_id, body, plugin)
    try:
        # Written before `submit_turn` reads the binding so this send runs at its level and
        # the next inherits it. After the claim on purpose: a send that only queues gets no
        # turn at the new level, and moving the stored one would leave the control reading a
        # level nothing runs at.
        if stored is not None and body.permission_level is not None:
            _ = await store.set_permission_level(conversation_id, body.permission_level)
        if stored is not None and body.agent is not None:
            await store.set_agent_name(conversation_id, agent_name)
        if body.effort is not None:
            await store.set_effort(conversation_id, body.effort or None)
        try:
            created = await submit_turn(
                request,
                prompt=body.prompt,
                conversation_id=conversation_id,
                models=models,
                attachment_ids=body.attachment_ids,
                file_refs=body.file_refs,
                command=body.command.recorded() if body.command else None,
                ephemeral=body.ephemeral,
                plugin=plugin,
            )
        except (ConversationBusyError, HTTPException) as exc:
            if isinstance(exc, HTTPException) and (
                exc.status_code != 409 or exc.detail != deps.CONVERSATION_BUSY_DETAIL
            ):
                raise
            # Another turn took the thread: restore the binding, as this send only queues
            # (a turn item carries its own picks).
            if stored is not None and body.permission_level is not None:
                _ = await store.set_permission_level(conversation_id, stored.permission)
            if stored is not None and body.agent is not None:
                await store.set_agent_name(conversation_id, stored.agent_name)
            if stored is not None and body.effort is not None:
                await store.set_effort(conversation_id, stored.effort)
            return await _queued_after_losing(request, registry, conversation_id, body, plugin)
        # Only once submitted: a rejected send leaves the unfinished turn, so it keeps the
        # marker. The claim doesn't settle that; `submit` has its own check, and a race it
        # catches becomes a 409 from in here.
        await _retire_stop_marker(store, conversation_id, body)
        if plugin is None:
            _resumed(request, conversation_id)
        return created
    finally:
        deps.release_conversation(request, conversation_id)


@contextmanager
def _abandons_redo(store: ConversationStore, conversation_id: str) -> Generator[None]:
    """Put the leaf a regenerate or edit moved back if its turn can't be submitted, or the
    thread would end on a prompt whose answer is out of reach."""
    try:
        yield
    except BaseException:
        store.abandon_redo(conversation_id)
        raise


@router.post("/regenerate", status_code=202, response_model=ChatCreated)
async def regenerate(body: RegenerateCreate, request: Request) -> ChatCreated:
    """Re-answer a turn: drop back to the user request that produced ``message_id`` and run
    again with no new prompt, recording a new version beside the old. A model override
    regenerates with a different model.

    A slash-command turn is re-answered with the command expanded again against what its
    name resolves to now; the fresh expansion replaces the stored one in the replayed
    request (``agent.history.with_turn_context``)."""
    store = deps.store(request)
    if not await store.exists(body.conversation_id, OPERATOR_ID):
        raise gone("thread")
    await deps.require_private_open(request, body.conversation_id)
    await _after_restore(request)
    # Claimed before the model resolve and the leaf-moving `regenerate_point`, both real
    # `await`s a near-simultaneous regenerate/edit could slip through, since neither request
    # has registered a run. Released once this request settles, win or lose.
    deps.claim_conversation(request, body.conversation_id)
    try:
        models = await thread_models(request, body.conversation_id, body.endpoint_id, body.model)
        if body.restore_files is not None:
            valid = await store.is_reseat_point(
                body.conversation_id, body.message_id, regenerate=True
            )
            if not valid:
                raise gone("message")
            # Planned against the leaf as it is now; `regenerate_point` moves it.
            await _rewind_reporting(
                request, body.conversation_id, body.message_id, body.restore_files.preview_token
            )
        if not await store.regenerate_point(body.conversation_id, body.message_id):
            raise gone("message")
        # The turn that showed the standing blocks may be the one just set aside.
        LEDGER.forget(body.conversation_id)
        with _abandons_redo(store, body.conversation_id):
            created = await submit_turn(
                request,
                prompt=None,
                conversation_id=body.conversation_id,
                models=models,
                # After `regenerate_point`, which puts the re-answered turn at the leaf;
                # before it this would report whichever turn the thread ended on. `@`
                # references need no such step: their marker persisted with the prompt.
                command=(await store.turn_stamps(body.conversation_id)).command,
            )
        _resumed(request, body.conversation_id)
        return created
    finally:
        deps.release_conversation(request, body.conversation_id)


@router.post("/edit", status_code=202, response_model=ChatCreated)
async def edit(body: EditCreate, request: Request) -> ChatCreated:
    """Re-ask a changed request: branch from the edited turn's parent and run the new prompt,
    recording a new version of the turn and a fresh answer beside the original.

    The turn's command and `@` references carry forward while the new text still names
    them. The inline edit box is a plain textarea with no picker, so a client can't re-send
    either, and dropping them would turn a typo fix in `/reviewer chekc …` into an ordinary
    message. As in the composer, the text is the turn of record: a stamp survives only
    while the prompt carries its token, and deleting `/name` means they no longer meant it."""
    if not body.prompt.strip() and not body.attachment_ids:
        raise HTTPException(status_code=422, detail="Write a message first.")
    await _validate_attachments(request, body.attachment_ids)
    store = deps.store(request)
    if not await store.exists(body.conversation_id, OPERATOR_ID):
        raise gone("thread")
    await deps.require_private_open(request, body.conversation_id)
    await _after_restore(request)
    # Claimed as in regenerate, before the model resolve and `edit_point`.
    deps.claim_conversation(request, body.conversation_id)
    try:
        models = await thread_models(request, body.conversation_id, body.endpoint_id, body.model)
        # Before `edit_point`, which reseats the leaf to this request's parent.
        stamped = await store.turn_stamps(body.conversation_id, body.message_id)
        stamps = still_named(stamped, body.prompt)
        if body.restore_files is not None:
            valid = await store.is_reseat_point(
                body.conversation_id, body.message_id, regenerate=False
            )
            if not valid:
                raise gone("message")
            await _rewind_reporting(
                request, body.conversation_id, body.message_id, body.restore_files.preview_token
            )
        if not await store.edit_point(body.conversation_id, body.message_id):
            raise gone("message")
        LEDGER.forget(body.conversation_id)
        with _abandons_redo(store, body.conversation_id):
            created = await submit_turn(
                request,
                prompt=body.prompt,
                conversation_id=body.conversation_id,
                models=models,
                attachment_ids=body.attachment_ids,
                file_refs=stamps.file_refs,
                command=stamps.command,
            )
        _resumed(request, body.conversation_id)
        return created
    finally:
        deps.release_conversation(request, body.conversation_id)
