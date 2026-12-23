"""Recording a turn: extending the tree off the active leaf and queueing the durable write, plus
stop markers and pins on recorded nodes.
"""

from __future__ import annotations

from dataclasses import replace

from pydantic_ai import ModelMessage, ModelRequest, ModelResponse, UserPromptPart
from pydantic_ai.messages import CapabilityPart, StatePart

from core.parts import OPENING_CONTEXT, REREAD_CONTEXT
from runs.timings import ResponseTiming
from services.chassis_tail import chassis_tails, prompt_index, with_tails
from services.commands.spec import Invocation
from services.conversation_view import COMMAND_KEY, FILE_REFS_KEY

from .core import StoreCore
from .paths import active_path_model
from .projection import MESSAGE, project
from .rows import PersistJob, Row
from .tree import Node, Redo, Tree

#: The marker on a turn the thread returned to because redoing it wrote nothing. The client
#: matches both prefixes (`data/stopMarker.ts`). Field: ``{reason}``, the stop's own.
REGENERATE_UNANSWERED = "regenerate unanswered: {reason}"
EDIT_UNANSWERED = "edit unanswered: {reason}"


def _notes_redo(reason: str | None) -> bool:
    """Whether a marker says a redo went unanswered, not that the turn itself stopped."""
    prefixes = tuple(note.format(reason="") for note in (REGENERATE_UNANSWERED, EDIT_UNANSWERED))
    return reason is not None and reason.startswith(prefixes)


class RecordingMixin(StoreCore):
    def record(
        self,
        conversation_id: str,
        new_messages: list[ModelMessage],
        attachment_ids: list[str] | None = None,
        file_refs: list[str] | None = None,
        command: Invocation | None = None,
        blocked_reason: str | None = None,
        timings: list[ResponseTiming] | None = None,
        prompt_id: str | None = None,
    ) -> list[str]:
        """Hot path: extend the tree off the active leaf and queue the durable write,
        returning the ids of the nodes it created (empty when it wrote nothing).

        Only projects and serializes here; the drainer encrypts before the write. An evicted
        thread is reloaded first, blocking on the read and raising
        :class:`ConversationUnavailableError` when the rows cannot be opened. New messages
        branch automatically when a regenerate/edit moved the active leaf back.

        ``prompt_id`` says the turn's user request is already in the tree
        (:meth:`record_prompt`), so ``new_messages`` is only what followed it: nothing in it
        is stamped as the request, and a ``blocked_reason`` with no response to carry it
        lands on the prompt node, unless the turn redid one that has an answer to go back to
        (:meth:`_return_from_redo`).

        ``attachment_ids``/``file_refs``/``command`` belong to the turn's first user
        request, which is stored exactly as sent. The ids are stamped on its node and row
        (chips).

        ``blocked_reason``, when the turn ended blocked (a usage, loop, context or time
        bound), stamps the first response, the node ``project_tree`` keys the view by, so a
        reload shows the live stop marker. ``timings`` are per-response wall-clock in
        production order, zipped onto the response nodes so a cold thread's time can be
        totalled like its tokens."""
        if not new_messages:
            if (
                prompt_id is not None
                and blocked_reason
                and not self._return_from_redo(conversation_id, prompt_id, blocked_reason)
            ):
                self.stamp_block(conversation_id, prompt_id, blocked_reason)
            return []
        tree = self.cache_get(conversation_id)
        if tree is None:
            # Evicted, or deleted mid-turn (`_persist_messages` re-checks the row).
            tree = self.hydrate_blocking(conversation_id)
        added = tree.append_chain(new_messages)
        answered = any(isinstance(n.message, ModelResponse) for n in added)
        if tree.redo is not None:
            if answered:
                self._clear_redo_notes(conversation_id, tree, tree.redo)
            # An edit writes its prompt down before it is answered.
            awaited = tree.redo.edit and tree.redo.prompt_id is None and prompt_id is None
            tree.redo = replace(tree.redo, prompt_id=added[0].id) if awaited else None
        # A turn blocked before any response (a bound tripping in the pre-model setup)
        # has no response node, so its user request carries the stop marker.
        blocked_on_request = bool(blocked_reason) and not answered
        if blocked_on_request and prompt_id is not None:
            self.stamp_block(conversation_id, prompt_id, blocked_reason or "")
            blocked_on_request = False
            blocked_reason = None
        rows: list[Row] = []
        # A turn whose request is already recorded has no request left to stamp.
        stamped = prompt_id is not None
        blocked_stamped = False
        # One timing per response, in production order. A short list leaves the rest null
        # rather than misattributing one response's time to another.
        pending_timings = iter(timings or ())
        for node in added:
            # Attachments belong to the turn's first user request: stamp before serializing.
            if not stamped and getattr(node.message, "kind", "") == "request":
                if attachment_ids:
                    node.attachment_ids = list(attachment_ids)
                # `@` references and the picked command ride the request's ``metadata``:
                # the library serializes it, never sends it to a provider, and it lands in
                # the sealed blob, whereas a column would need sealing of its own (host
                # paths are operator data). The command is stored as its invocation, never
                # its expansion, so a regenerate re-expands the current template.
                stamp = {
                    **({FILE_REFS_KEY: list(file_refs)} if file_refs else {}),
                    **(
                        {COMMAND_KEY: {"name": command.name, "argument": command.argument}}
                        if command is not None
                        else {}
                    ),
                }
                if stamp:
                    node.message.metadata = {
                        **(getattr(node.message, "metadata", None) or {}),
                        **stamp,
                    }
                if blocked_on_request:
                    node.blocked_reason = blocked_reason
                stamped = True
            if (
                not blocked_stamped
                and blocked_reason
                and not blocked_on_request
                and isinstance(node.message, ModelResponse)
            ):
                node.blocked_reason = blocked_reason
                blocked_stamped = True
            if isinstance(node.message, ModelResponse):
                timing = next(pending_timings, None)
                if timing is not None:
                    node.llm_ms = timing.llm_ms
                    node.ttft_ms = timing.ttft_ms
                    node.tool_ms = timing.tool_ms
            kind, text = project(node.message)
            blob = MESSAGE.dump_json(node.message).decode()
            rows.append(
                Row(
                    id=node.id,
                    parent_id=node.parent_id,
                    seq=node.seq,
                    kind=kind,
                    text=text,
                    blob=blob,
                    attachment_ids=node.attachment_ids,
                    blocked_reason=node.blocked_reason,
                    llm_ms=node.llm_ms,
                    ttft_ms=node.ttft_ms,
                    tool_ms=node.tool_ms,
                )
            )
        self._submit(
            PersistJob(
                kind="messages",
                conversation_id=conversation_id,
                active_leaf_id=tree.stored_leaf_id,
                rows=rows,
                model=active_path_model(tree.path_to(tree.stored_leaf_id)),
            )
        )
        return [node.id for node in added]

    def _clear_redo_notes(self, conversation_id: str, tree: Tree, redo: Redo) -> None:
        """Clear what earlier unanswered redos noted on any version of the turn ``redo``
        has now answered."""
        for node_id in tree.turn_versions(redo):
            if _notes_redo(tree.nodes[node_id].blocked_reason):
                self._unblock(conversation_id, tree.nodes[node_id])

    def _return_from_redo(self, conversation_id: str, prompt_id: str, reason: str) -> bool:
        """Put the thread back where it stood before a regenerate or an edit that ended with
        nothing written, noting on that turn why; False when there is no such answer.

        Left on the bare prompt, the thread would show no answer, and after a regenerate no
        version switcher to reach the old one by. An edited prompt stays, as a version of
        the prompt it changed."""
        tree = self.cache_get(conversation_id)
        redo = tree.redo if tree is not None else None
        if tree is None or redo is None or (redo.edit and redo.prompt_id != prompt_id):
            return False
        answered = tree.answered_before_redo()
        tree.redo = None
        if not answered:
            return False
        if redo.edit:
            self.stamp_block(conversation_id, prompt_id, reason)
        note = EDIT_UNANSWERED if redo.edit else REGENERATE_UNANSWERED
        self.stamp_block(conversation_id, redo.turn_id, note.format(reason=reason))
        tree.active_leaf_id = redo.leaf_id
        self._move_leaf(conversation_id, tree.active_leaf_id)
        return True

    def recorded_request(self, conversation_id: str, node_id: str) -> ModelRequest | None:
        """A request already in the cached tree, or None. Sync, for the stop-flush hooks."""
        tree = self._cache.get(conversation_id)
        node = tree.nodes.get(node_id) if tree is not None else None
        return node.message if node and isinstance(node.message, ModelRequest) else None

    def record_prompt(
        self,
        conversation_id: str,
        prompt: ModelRequest,
        *,
        attachment_ids: list[str] | None = None,
        file_refs: list[str] | None = None,
        command: Invocation | None = None,
    ) -> str:
        """Write the operator's prompt down **as the turn begins**, returning its node id.

        Recording it first means a thread opened mid-run shows the prompt and a cancel
        cannot lose it. It becomes the new leaf, so the turn's output is its child
        (:meth:`record` with ``prompt_id``). Stamps match those :meth:`record` applies."""
        return self.record(
            conversation_id,
            [prompt],
            attachment_ids=attachment_ids,
            file_refs=file_refs,
            command=command,
        )[0]

    async def leaf_id(self, conversation_id: str) -> str | None:
        """The active leaf — on a regenerate, the request about to be re-answered."""
        return (await self.tree(conversation_id)).active_leaf_id

    def cached_leaf_id(self, conversation_id: str) -> str | None:
        """:meth:`leaf_id` for a caller that can't await; None for an evicted thread."""
        tree = self._cache.get(conversation_id)
        return tree.active_leaf_id if tree is not None else None

    def amend_request(self, conversation_id: str, node_id: str, sent: ModelRequest) -> None:
        """Bring a recorded prompt up to ``sent``, the prompt as it went out, durably.

        ``sent`` opens on the prompt part: the operator's, or the message a woken turn opened
        on. Where what it carries differs (a regenerate swapped the context, or in a request
        stored before typed context, the tail), the sent context replaces the stored one;
        the parts after it are appended, skipping any already held (a resumed turn amends
        the same prompt again). The stored stamps stay. A no-op for an unknown node, a
        response, or a request without the prompt."""
        tree = self._cache.get(conversation_id)
        if tree is None:
            tree = self.hydrate_blocking(conversation_id)
        node = tree.nodes.get(node_id)
        if node is None or not isinstance(node.message, ModelRequest) or not sent.parts:
            return
        stored = node.message
        prompt, later = sent.parts[0], sent.parts[1:]
        held = list(stored.parts)
        tails = chassis_tails(stored)
        if isinstance(prompt, CapabilityPart):
            # A turn opened by a delivered message: the same part, by its record id.
            at = next(
                (
                    i
                    for i, p in enumerate(stored.parts)
                    if isinstance(p, CapabilityPart) and p.record_id == prompt.record_id
                ),
                None,
            )
            if at is None:
                return
        else:
            at = prompt_index(stored)
            if at is None:
                return
            old = stored.parts[at]
            if not isinstance(prompt, UserPromptPart) or not isinstance(old, UserPromptPart):
                return
            if prompt.content != old.content:
                # The library's own prompt carries no tail record; only a swapped one does.
                held[at] = replace(old, content=prompt.content)
                tails[at] = chassis_tails(sent).get(0, 0)
        # State the sent prompt no longer carries was dropped for a regenerate.
        held = [p for p in held if not isinstance(p, StatePart) or p in later]
        reread = [p for p in later if isinstance(p, REREAD_CONTEXT)]
        if reread != [p for p in held[at + 1 :] if isinstance(p, REREAD_CONTEXT)]:
            # A regenerate sent fresh context in place of the stored one: the stored
            # context becomes what was sent, in its order, so the next turn replays those
            # bytes. The listings and what started the turn are its facts: one the sender
            # did not carry is kept.
            context = [p for p in later if isinstance(p, OPENING_CONTEXT)]
            facts = [
                p
                for p in held[at + 1 :]
                if isinstance(p, OPENING_CONTEXT)
                and not isinstance(p, REREAD_CONTEXT)
                and p not in context
            ]
            rest = [p for p in held[at + 1 :] if not isinstance(p, OPENING_CONTEXT)]
            held = [*held[: at + 1], *facts, *context, *rest]
        held += [part for part in later if part not in held]
        amended = with_tails(replace(stored, parts=held), tails)
        if amended == stored:
            return
        node.message = amended
        self._submit(
            PersistJob(
                kind="amend",
                conversation_id=conversation_id,
                message_id=node.id,
                blob=MESSAGE.dump_json(node.message).decode(),
            )
        )

    def stamp_block(self, conversation_id: str, node_id: str, reason: str) -> None:
        """Stamp a stop marker on a node that is already recorded, durably.

        The prompt of a turn that stopped before producing anything is the only place its
        marker can go. A node that already has one keeps it: the first stop explains the
        turn. A note about an earlier redo gives way."""
        tree = self._cache.get(conversation_id)
        if tree is None:
            tree = self.hydrate_blocking(conversation_id)
        node = tree.nodes.get(node_id)
        if node is None or not (node.blocked_reason is None or _notes_redo(node.blocked_reason)):
            return
        node.blocked_reason = reason
        self._submit(
            PersistJob(
                kind="block",
                conversation_id=conversation_id,
                message_id=node.id,
                blocked_reason=reason,
            )
        )

    async def set_pin(self, conversation_id: str, message_id: str, pinned: bool) -> bool:
        """Pin or unpin a turn (by its branch node id). Returns False if unknown.
        Queued behind any in-flight message writes so it lands on a persisted row."""
        tree = await self.tree(conversation_id)
        node = tree.nodes.get(message_id)
        if node is None:
            return False
        node.pinned = pinned
        self._submit(
            PersistJob(
                kind="pin", conversation_id=conversation_id, message_id=message_id, pinned=pinned
            )
        )
        return True

    async def clear_blocked_reason(self, conversation_id: str, message_id: str) -> bool:
        """Retire the persistent stop marker on the turn whose branch node is
        ``message_id``. Returns False if the node is unknown or was never blocked.

        A stop marker invites a resume; once the operator has resumed, it is cleared so it
        does not accumulate down the transcript. Durable, like the marker itself, and queued
        behind in-flight message writes so it lands on a persisted row.

        An unrecognized ``message_id`` falls back to the newest blocked turn on the active
        path: for a turn that stopped before anything was persisted, the client's id is its
        own optimistic one, and it can only name the turn being streamed, the newest."""
        tree = await self.tree(conversation_id)
        node = tree.nodes.get(message_id)
        if node is None:
            node = next(
                (n for n in reversed(tree.active_path()) if n.blocked_reason is not None), None
            )
        if node is None or node.blocked_reason is None:
            return False
        self._unblock(conversation_id, node)
        return True

    def _unblock(self, conversation_id: str, node: Node) -> None:
        node.blocked_reason = None
        self._submit(
            PersistJob(kind="unblock", conversation_id=conversation_id, message_id=node.id)
        )
