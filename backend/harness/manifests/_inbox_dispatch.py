"""Starting the next turn from a conversation's inbox (``runs/inbox.py``).

A live run drains its thread's inbox at every model request, so this only acts on a thread
with nothing running: when a run ends, when a delivery lands on an idle thread, and on boot
for whatever the journal held across a restart.

**What the turn opens on** is the inbox's lead. An operator message opens a turn composed
exactly as if they had just sent it (``routes/chat/queued.py``). Anything else opens an
unattended turn, the same kind a sub-agent wake opens. Everything else deliverable rides
into that turn's first request, in delivery order.

**Four things keep a thread idle with messages waiting.** The operator's Stop holds it
until they act again. A private thread waits while the Private area is locked, since its
files are unmounted, and goes on when the area opens. A delegation tree that has taken
:data:`WAKE_CHAIN_LIMIT` turns without the operator stops driving itself. And a thread no
turn can be opened on (its endpoint or agent is gone) stops trying. In the last two,
deliveries wait in their inboxes and go out with the operator's next turn in the tree. None
of them drops anything.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Collection
from contextlib import suppress
from dataclasses import replace
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from pydantic_ai.messages import CapabilityPart

from agent.injected import injected_part
from agent.recompose import ParkedFacts, Recomposed, register_recompose
from core.exceptions import HephaestusError
from core.parts import COMMAND_FINISHED_TOPIC
from core.tasks import wait_all
from harness.manifest import HarnessContext
from harness.manifests._subagent_tree import Settling
from harness.turns import UnattendedTurns
from models.subagent import SubagentRecord
from routes.chat import ConversationBusyError, submit_queued
from routes.chat.thread_composer import ThreadComposer
from runs import QueuedMessage, Run, RunRegistry, ShuttingDownError
from runs.stop import StopCause
from services.agents.definition import ToolAccess
from services.conversations import ConversationStore
from services.notifications import NotificationService
from services.private_area import PrivateArea
from services.subagent_store import REPORTED_STATUSES, SubagentStore
from services.subagents import ROOT_HANDLE
from services.workspace import split_workspace_key

logger = logging.getLogger(__name__)


def _said(exc: Exception) -> str:
    """Why a turn could not start, as a sentence for a notification."""
    if isinstance(exc, HTTPException):
        text = str(exc.detail)
    elif isinstance(exc, HephaestusError):
        text = str(exc)
    else:
        return "Something went wrong; the backend log has the detail."
    return f"{text[:1].upper()}{text[1:].rstrip('.')}."


#: The kind a turn opened by an agent's delivery is submitted under (``runs/lanes.py``).
WAKE_KIND = "wake"

#: How many turns a delegation tree may take without the operator saying anything, before
#: wakes stop. A safety rail rather than a setting: every wake is a full turn against a
#: large context, and agents waking each other need no human.
WAKE_CHAIN_LIMIT = 25

#: Model requests in the turn a stalled or capped agent gets to file its report: the
#: report call, then the reply that ends the turn.
GRACE_REQUESTS = 2

#: What wakes a thread whose unattended turn a clean shutdown cut off.
INTERRUPTED = (
    "The platform restarted during the turn you were taking on your own. Carry on from where "
    + "it stopped, starting with what had just arrived."
)

_REPORT_ONLY = ToolAccess(allow=frozenset())

#: How many thread→root mappings are remembered.
_ROOTS_CACHED = 512

#: How many message-to-ledger-prompt notes are remembered.
_LEDGER_NOTES_CACHED = 512

#: The longest :meth:`InboxDispatcher.settle` waits. It waits only on its own thread's
#: dispatches, so reaching this means one is stuck.
SETTLE_TIMEOUT_S = 10.0


class InboxDispatcher:
    """Starts the turn that takes a waiting inbox, for a thread with nothing running."""

    def __init__(self, ctx: HarnessContext) -> None:
        self._ctx: HarnessContext = ctx
        self._runs: RunRegistry = ctx.services.get(RunRegistry)
        self._conversations: ConversationStore = ctx.services.get(ConversationStore)
        self._locks: OrderedDict[str, asyncio.Lock] = OrderedDict()
        # Consecutive unattended turns per tree root, cleared whenever the operator drives
        # the tree. In memory on purpose: a rail against a runaway loop, not a fact.
        self._chain: OrderedDict[str, int] = OrderedDict()
        self._roots: OrderedDict[str, str] = OrderedDict()
        # The (ledger thread, prompt) a delivered message was sent under, by message id. A
        # restart drops it and the wake falls back to the prompt stored on the agent's row.
        self._message_ledger: OrderedDict[str, tuple[str, str]] = OrderedDict()
        # Threads of each tree left waiting at the ceiling, by root.
        self._stalled: dict[str, set[tuple[str, str]]] = {}
        self._private: PrivateArea | None = ctx.services.get_optional(PrivateArea)
        if self._private is not None:
            self._private.on_open(self._private_opened)
        # Private threads whose next turn waits for the area to open.
        self._locked_away: set[tuple[str, str]] = set()
        self._kicks: set[asyncio.Task[None]] = set()
        # What may still start a turn on each thread: its scheduled dispatches, and each
        # ended run whose dispatch hook hasn't finished (keyed by run id in `_ending`).
        self._work: dict[str, set[asyncio.Future[None]]] = {}
        self._ending: dict[str, asyncio.Future[None]] = {}
        #: The status each agent had ended with, by the run that woke it since on a message
        #: its parent did not send. Such a turn owes no report: the one it filed stands.
        self.standing: dict[str, str] = {}
        #: Marked by whoever reports an agent's turn (``_subagent_wake.py``).
        self.settling: Settling = Settling()
        #: Set once the inboxes an earlier process journalled are back, stops included.
        self.restored: asyncio.Event = asyncio.Event()
        self._turns: UnattendedTurns = UnattendedTurns(ctx)
        self._composer: ThreadComposer = self._turns.composer
        register_recompose(self._runs, WAKE_KIND, self._recompose)

    async def _recompose(self, facts: ParkedFacts) -> Recomposed:
        if facts.conversation_id is not None:
            # `observed` cannot await, and it knows a root wake only by the root noted here.
            _ = await self.root_of(facts.conversation_id)
        records = self._ctx.services.get_optional(SubagentStore)
        row = (
            await records.by_child(facts.conversation_id)
            if records is not None and facts.conversation_id is not None
            else None
        )
        return await self._composer.recompose(
            facts, kind=WAKE_KIND, depth=row.depth if row is not None else 0
        )

    @property
    def pending(self) -> bool:
        return bool(self._kicks)

    async def drain(self) -> None:
        """Wait for scheduled dispatches; for shutdown and for tests."""
        await wait_all(self._kicks)

    async def settle(self, conversation_id: str) -> None:
        """Return once nothing is about to start a turn on this thread: a run that ended
        on it whose dispatch hasn't run, a scheduled dispatch, or one in progress. A
        dispatch scheduled while this waits is waited on too. Bounded, so a stuck dispatch
        cannot hold a client's request open."""
        with suppress(TimeoutError):
            async with asyncio.timeout(SETTLE_TIMEOUT_S):
                while True:
                    work = self._work.get(conversation_id)
                    if work:
                        _ = await asyncio.wait(set(work))
                        continue
                    async with self._lock_for(conversation_id):
                        pass
                    if not self._work.get(conversation_id):
                        return

    def _track(self, conversation_id: str, work: asyncio.Future[None]) -> None:
        pending = self._work.setdefault(conversation_id, set())
        pending.add(work)

        def finished(_: asyncio.Future[None]) -> None:
            pending.discard(work)
            if not pending and self._work.get(conversation_id) is pending:
                del self._work[conversation_id]

        work.add_done_callback(finished)

    @property
    def _app(self) -> FastAPI:
        app = self._ctx.app
        if app is None:
            raise RuntimeError("the inbox dispatcher needs the app to start an operator turn")
        return app

    # -- the tree's budget --------------------------------------------------------------

    def remember_root(self, conversation_id: str, root: str) -> None:
        """Note which tree a spawned agent's thread belongs to."""
        if not root:
            return
        self._roots[conversation_id] = root
        self._roots.move_to_end(conversation_id)
        while len(self._roots) > _ROOTS_CACHED:
            _ = self._roots.popitem(last=False)

    def note_ledger_prompt(self, message_id: str, prompt: str | None, thread: str | None) -> None:
        """Remember which turn's prompt a message's sender was running under, and the
        thread whose ledger that prompt belongs to."""
        if prompt is None or thread is None:
            return
        self._message_ledger[message_id] = (thread, prompt)
        while len(self._message_ledger) > _LEDGER_NOTES_CACHED:
            _ = self._message_ledger.popitem(last=False)

    def _wake_prompt(self, message_id: str, row: SubagentRecord) -> str | None:
        """The prompt a wake of this agent files its changes under: the sender's, when the
        sender files in the ledger this agent does, else the one stored on its row."""
        owner, _ = split_workspace_key(row.workspace_key or "")
        noted = self._message_ledger.get(message_id)
        if noted is not None and noted[0] == (owner or row.child_conversation_id):
            return noted[1]
        return row.ledger_prompt_message_id

    async def root_of(self, conversation_id: str) -> str:
        cached = self._roots.get(conversation_id)
        if cached is not None:
            return cached
        records = self._ctx.services.get_optional(SubagentStore)
        row = await records.by_child(conversation_id) if records is not None else None
        root = (row.root_conversation_id or row.parent_conversation_id) if row else ""
        root = root or conversation_id
        self.remember_root(conversation_id, root)
        return root

    def unattended_turns(self, root: str) -> int:
        return self._chain.get(root, 0)

    def spend_budget(self, root: str) -> None:
        """Mark the tree's whole unattended-turn budget as used."""
        self._chain[root] = WAKE_CHAIN_LIMIT

    # -- the run-terminal seam ----------------------------------------------------------

    def observed(self, run: Run) -> None:
        """The sync half: an operator turn clears its tree's budget before anything reacts
        to it ending."""
        if run.kind == "chat" and run.conversation_id:
            root = self._roots.get(run.conversation_id, run.conversation_id)
            _ = self._chain.pop(root, None)
        if (
            run.kind == WAKE_KIND
            and run.stop_cause is StopCause.shutdown
            and run.conversation_id
            and self._roots.get(run.conversation_id) == run.conversation_id
        ):
            # Nobody is there to send it on, and what woke it has left the inbox. A spawned
            # agent is told on its own (``SubagentWake.restarted``).
            _ = self._runs.inbox(run.conversation_id, run.owner_id).enqueue(
                INTERRUPTED, source="system", notice="turn-interrupted"
            )
        if run.conversation_id:
            # Here rather than in `settled`: that runs as a task, which may not have
            # started by the time a client that saw the run end asks to settle.
            ending: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self._ending[run.id] = ending
            self._track(run.conversation_id, ending)

    async def settled(self, run: Run, _watched: bool) -> None:
        """The async half: a run on a thread ended, so whatever waits in its inbox gets the
        next turn, and an operator turn releases the threads its tree left waiting."""
        try:
            if run.conversation_id is None:
                return
            await self.dispatch(run.owner_id, run.conversation_id)
            if run.kind == "chat":
                root = await self.root_of(run.conversation_id)
                for owner_id, conversation_id in self._stalled.pop(root, set()):
                    await self.dispatch(owner_id, conversation_id)
        except Exception:
            logger.exception("inbox: could not dispatch after run %s", run.id)
        finally:
            ending = self._ending.pop(run.id, None)
            if ending is not None and not ending.done():
                ending.set_result(None)

    # -- dispatching --------------------------------------------------------------------

    def kick(self, owner_id: str, conversation_id: str) -> None:
        """Schedule a dispatch from synchronous code: a claim released with nothing having
        started a run, so nothing else will take what queued behind it."""
        if self._runs.closing or not self._runs.inbox(conversation_id, owner_id).messages:
            return
        task = asyncio.create_task(self.dispatch(owner_id, conversation_id))
        self._kicks.add(task)
        task.add_done_callback(self._kicks.discard)
        self._track(conversation_id, task)

    async def dispatch(self, owner_id: str, conversation_id: str) -> None:
        """Start the turn that takes this thread's inbox, if nothing is running on it and
        nothing holds it. Waits for the report of a turn that just ended on it, which decides
        what the next one owes."""
        while not await self._dispatched(owner_id, conversation_id):
            pass

    async def _dispatched(self, owner_id: str, conversation_id: str) -> bool:
        """One try at :meth:`dispatch`; False when a turn ended while it waited for the lock."""
        # Outside the lock: a report may need it to open the agent's report turn.
        await self.settling.wait(conversation_id)
        async with self._lock_for(conversation_id):
            if conversation_id in self.settling:
                return False
            await self._dispatch_locked(owner_id, conversation_id)
            return True

    async def _dispatch_locked(self, owner_id: str, conversation_id: str) -> None:
        while not self._runs.closing:
            if self._runs.active_run_for(conversation_id, owner_id) is not None:
                return
            inbox = self._runs.inbox(conversation_id, owner_id)
            if inbox.waiting_for_operator:
                return
            lead = inbox.lead()
            if lead is None or (lead.source != "operator" and self.stalled(conversation_id)):
                return
            if lead.notice == COMMAND_FINISHED_TOPIC and await self._has_ended(conversation_id):
                _ = inbox.withdraw(lead.id)
                continue
            if await self._waits_for_unlock(owner_id, conversation_id):
                return
            try:
                if lead.source == "operator":
                    _ = await submit_queued(self._app, conversation_id, lead)
                else:
                    await self._wake(owner_id, conversation_id, lead)
                return
            except ConversationBusyError, ShuttingDownError:
                return
            except HTTPException as exc:
                if exc.status_code == 409:
                    return
                reason = _said(exc)
            except Exception as exc:
                logger.exception("inbox: could not start %s on %s", lead.id, conversation_id)
                reason = _said(exc)
            if lead.source != "operator":
                return
            await self._hold_failed(owner_id, conversation_id, lead, reason)

    async def _has_ended(self, conversation_id: str) -> bool:
        """Whether this is a spawned agent's thread and its work is over, so a command it left
        running is no reason for another turn."""
        records = self._ctx.services.get_optional(SubagentStore)
        row = await records.by_child(conversation_id) if records is not None else None
        return row is not None and (row.standing_status or row.status) != "running"

    async def _waits_for_unlock(self, owner_id: str, conversation_id: str) -> bool:
        """Whether this is a private thread whose area is locked, noted to go on once it opens."""
        area = self._private
        if area is None or area.is_unlocked() or not await area.is_private(conversation_id):
            return False
        if area.is_unlocked():
            return False  # opened during the lookup, after `_private_opened` ran
        self._locked_away.add((owner_id, conversation_id))
        return True

    def _private_opened(self) -> None:
        waiting, self._locked_away = self._locked_away, set()
        for owner_id, conversation_id in waiting:
            self.kick(owner_id, conversation_id)

    async def _hold_failed(
        self, owner_id: str, conversation_id: str, lead: QueuedMessage, reason: str
    ) -> None:
        """Set aside an operator message that cannot start a turn, so it stops blocking what
        waits behind it. It shows as Held until the operator edits or releases it."""
        _ = self._runs.inbox(conversation_id, owner_id).hold(lead.id, True)
        notifications = self._ctx.capabilities.get_optional(NotificationService)
        if notifications is None:
            return
        try:
            _ = await notifications.notify(
                owner_id,
                "system",
                "Queued message could not start",
                body=(
                    f"Your queued message could not start, so it is held. {reason} "
                    + "Edit or release it to try again."
                ),
                conversation_id=conversation_id,
            )
        except Exception:
            logger.exception("inbox: could not say %s was set aside", lead.id)

    async def _wake(self, owner_id: str, conversation_id: str, lead: QueuedMessage) -> None:
        """Open an unattended turn on a delivery, within the tree's budget. A request that
        holds the thread's claim wins: it submits or releases, and either way drains the
        inbox, so the delivery stays queued."""
        self._runs.claim(conversation_id, owner_id)
        try:
            _ = await self._open_wake(owner_id, conversation_id, lead)
        finally:
            self._runs.release(conversation_id, owner_id)

    async def open_report_turn(
        self, owner_id: str, conversation_id: str, note: QueuedMessage
    ) -> bool:
        """Open the one short turn a limit-stopped agent gets to file its report, on ``note``
        rather than the inbox's lead: capped at :data:`GRACE_REQUESTS` requests, outside the
        tree's budget, and taking no message. False when it could not open, the agent was
        stopped, or its private thread is locked."""
        async with self._lock_for(conversation_id):
            if await self._waits_for_unlock(owner_id, conversation_id):
                return False
            if self._runs.closing or self._runs.active_run_for(conversation_id, owner_id):
                return False
            try:
                self._runs.claim(conversation_id, owner_id)
            except ConversationBusyError:
                return False
            try:
                return await self._open_wake(owner_id, conversation_id, note, report_only=True)
            except Exception:
                logger.exception("inbox: could not open a report turn on %s", conversation_id)
                # A failure after the turn was submitted still leaves that turn to report.
                return self._runs.active_run_for(conversation_id, owner_id) is not None
            finally:
                self._runs.release(conversation_id, owner_id)

    async def _open_wake(
        self,
        owner_id: str,
        conversation_id: str,
        lead: QueuedMessage,
        *,
        report_only: bool = False,
    ) -> bool:
        root = await self.root_of(conversation_id)
        spent = self._chain.get(root, 0)
        if spent >= WAKE_CHAIN_LIMIT and not report_only:
            await self._stall(root, owner_id, conversation_id)
            return False
        records = self._ctx.services.get_optional(SubagentStore)
        row = await records.by_child(conversation_id) if records is not None else None
        if (report_only and row is None) or (row is not None and row.status == "cancelled"):
            return False  # only the operator takes a stopped agent up again
        # A turn that owed no report and died with an earlier process left the row open.
        ended = (row.standing_status or row.status) if row is not None else ""
        try:
            thread = await self._composer.resolve(owner_id, conversation_id)
            applied, models = thread.applied, thread.models
        except Exception as exc:
            # Nothing can run the thread (its endpoint or agent is gone). Retrying on every
            # dispatch would leave every delivery behind this one stuck in silence, so the
            # thread waits for the operator, whose turn takes the deliveries with it.
            logger.warning("inbox: cannot open a turn on %s", conversation_id, exc_info=True)
            if report_only:
                return False
            reason = _said(exc)
            await self._stall(root, owner_id, conversation_id, reason=reason)
            return False
        # Nobody is in front of a wake turn, so it is not offered the tools that stop and
        # wait for someone.
        disabled = await self._composer.disabled(
            owner_id,
            kind=WAKE_KIND,
            vision=models.vision,
            applied=applied,
            depth=row.depth if row is not None else 0,
        )
        run_id = uuid4().hex
        parent = await self.parent_handle(row) if row is not None else ""
        if (
            not report_only
            and ended in REPORTED_STATUSES
            and not (lead.source == "agent" and lead.sender == parent)
        ):
            self.standing[run_id] = ended
        reopened = False
        try:
            if row is not None and records is not None:
                # Before the run exists: one that ends at once settles the row, and a later
                # write would leave the agent working forever.
                await records.reopen(row.id, run_id, standing=self.standing.get(run_id))
                reopened = True
            opening = injected_part(lead)
            _ = await self._turns.submit(
                run_id=run_id,
                # The part a delivery injected into a running turn arrives as, so the model
                # cannot tell which road it took, nor read it as the operator.
                prompt=lead.text,
                prompt_part=opening if isinstance(opening, CapabilityPart) else None,
                # A report or a notice: an address in it was never seen by the operator.
                operator_prompt=False,
                conversation_id=conversation_id,
                models=models,
                instruction_providers=thread.instruction_providers,
                disabled_tools=disabled,
                # A report turn offers no tool but `subagent_report`, which no setting withholds.
                binding=replace(applied.binding, tools=_REPORT_ONLY)
                if report_only
                else applied.binding,
                owner_id=owner_id,
                kind=WAKE_KIND,
                ephemeral=row is not None,
                max_requests=GRACE_REQUESTS if report_only else applied.agent.max_requests,
                # Edits belong to the turn that sent the message when it files in the same
                # thread's ledger as this agent, else to the one that launched the agent. A
                # wake that took several messages files under its lead message's prompt.
                ledger_prompt_message_id=(
                    self._wake_prompt(lead.id, row) if row is not None else None
                ),
                takes_messages=not report_only,
            )
        except BaseException:
            _ = self.standing.pop(run_id, None)
            if reopened and row is not None and records is not None:
                await records.restore(row.id, ended)
            raise
        inbox = self._runs.inbox(conversation_id, owner_id)
        # No await since the run was registered, so it has taken nothing yet: what waits here
        # is what its first request takes, and `deliver` sees to anything later.
        instructed = any(m.source == "agent" and m.sender == parent for m in inbox.deliverable())
        now_owes = instructed and self.standing.pop(run_id, None) is not None
        inbox.take(lead)
        if report_only:
            return True
        self._chain[root] = spent + 1
        self._chain.move_to_end(root)
        while len(self._chain) > 64:
            _ = self._chain.popitem(last=False)
        if now_owes and row is not None and records is not None:
            await records.owe_report(row.id)
        return True

    async def parent_handle(self, row: SubagentRecord) -> str:
        """The name an agent's parent sends messages under, unique in their tree."""
        records = self._ctx.services.get(SubagentStore)
        parent = await records.by_child(row.parent_conversation_id)
        return parent.handle if parent is not None else ROOT_HANDLE

    async def _stall(
        self, root: str, owner_id: str, conversation_id: str, *, reason: str | None = None
    ) -> None:
        """Leave a thread's deliveries waiting for the operator: at the tree's ceiling, or
        with ``reason`` when no turn can be opened on it. The operator is told the first
        time the tree stops so they know it is waiting on them."""
        waiting = self._stalled.setdefault(root, set())
        first = not waiting
        waiting.add((owner_id, conversation_id))
        logger.warning(
            "inbox: deliveries on %s wait for the operator (%s)",
            conversation_id,
            reason or f"the tree under {root} took {WAKE_CHAIN_LIMIT} turns unattended",
        )
        if not first:
            return
        notifications = self._ctx.capabilities.get_optional(NotificationService)
        if notifications is None:
            return
        cause = (
            f"This thread's sub-agents ran {WAKE_CHAIN_LIMIT} turns without you, so their "
            + "reports are held."
            if reason is None
            else f"This thread's sub-agent reports could not start a turn. {reason}"
        )
        try:
            _ = await notifications.notify(
                owner_id,
                "system",
                "Sub-agents paused for you",
                body=f"{cause} Write anything in this thread to release them.",
                conversation_id=root,
            )
        except Exception:
            logger.exception("inbox: could not say the tree under %s paused", root)

    async def threads_deleted(
        self, _owner_id: str, thread_ids: Collection[str], _private: frozenset[str]
    ) -> None:
        self.forget_threads(set(thread_ids))

    def forget_threads(self, thread_ids: set[str]) -> None:
        """Drop what is noted as waiting on these threads or on a tree rooted at one."""
        self._locked_away = {entry for entry in self._locked_away if entry[1] not in thread_ids}
        for root, waiting in list(self._stalled.items()):
            kept = {entry for entry in waiting if entry[1] not in thread_ids}
            if root in thread_ids or not kept:
                del self._stalled[root]
            else:
                self._stalled[root] = kept

    def stalled(self, conversation_id: str) -> bool:
        """Whether this thread's deliveries wait for the operator's next turn: the tree hit
        its unattended-turn ceiling, or no turn could be opened on the thread."""
        return any(
            conversation_id == waiting
            for threads in self._stalled.values()
            for _owner, waiting in threads
        )

    def _lock_for(self, conversation_id: str) -> asyncio.Lock:
        lock = self._locks.get(conversation_id)
        if lock is None:
            lock = self._locks.setdefault(conversation_id, asyncio.Lock())
        self._locks.move_to_end(conversation_id)
        while len(self._locks) > 64:
            # Only ever drop an idle one: evicting a held lock would let a second dispatch
            # into a thread that one is already mid-way through.
            oldest, candidate = next(iter(self._locks.items()))
            if candidate.locked():
                break
            _ = self._locks.pop(oldest)
        return lock
