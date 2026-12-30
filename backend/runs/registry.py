"""The RunRegistry: launch, track, bound, and cancel Runs.

Runs are in-process asyncio tasks gated by per-lane concurrency slots (bursts wait in
``queued``); the lane follows from the run's ``kind`` (``runs/lanes.py``). The registry
owns queued→running, the terminal-state mapping, the inactivity bound, and cancellation, so
every orchestrator inherits them. No run has an elapsed-time bound.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from enum import Enum
from functools import partial
from typing import Literal, override
from uuid import uuid4

from core.callbacks import Callbacks
from core.diagnostics import plain_error
from core.exceptions import DegradedCapabilityError
from core.tasks import STOP_TIMEOUT_S
from core.untrusted import wrap_untrusted

from .endpoint_gate import Endpoint, EndpointGate, WaitListener
from .events import (
    EventBody,
    LimitNotice,
    RunDequeued,
    RunEnded,
    RunError,
    RunQueued,
    RunStarted,
    now_utc,
)
from .inbox import NO_JOURNAL, ConversationInbox, InboxDispatch, InboxJournal
from .lanes import LaneGate, LaneLimits, is_chat_turn
from .parked import NO_PARKED_JOURNAL, ParkedJournal
from .run import Orchestrator, Run, RunStatus
from .scope import current_run
from .stop import StopCause
from .stream import RunStream

logger = logging.getLogger(__name__)

#: How many inboxes are kept before idle ones are dropped.
_INBOXES_KEPT = 256


class Unset(Enum):
    UNSET = object()


UNSET = Unset.UNSET


def _ended(run: Run) -> RunEnded:
    match run.status:
        case RunStatus.done:
            return RunEnded(outcome="done", detail=run.detail)
        case RunStatus.blocked:
            return RunEnded(outcome="blocked", detail=run.detail, code=run.end_code)
        case RunStatus.cancelled:
            return RunEnded(outcome="cancelled", detail=run.detail)
        case _:
            raise ValueError(f"run {run.id} has no ended outcome for status {run.status}")


class ConversationBusyError(Exception):
    """Raised by ``claim`` or ``submit`` when a live run or another in-flight claim already
    holds ``conversation_id``; the atomic backstop behind the routes' 409 guards
    (``deps.claim_conversation``).

    ``submit`` is atomic on its own (no ``await`` between check and register), but a route
    with a real ``await`` before its own mutation or submit (a model resolve, an orphan
    lookup) can have two requests both see "no live run". ``claim`` closes that: take it
    before the first such ``await`` and release it in a ``finally``.
    """

    def __init__(self, conversation_id: str) -> None:
        super().__init__(f"a run is already in progress for conversation {conversation_id!r}")
        self.conversation_id: str = conversation_id


class ShuttingDownError(DegradedCapabilityError):
    """Raised by ``submit`` once shutdown has begun: it has already stopped the live runs, so
    nothing would stop a new one."""

    def __init__(self) -> None:
        super().__init__("Hephaestus is shutting down, so nothing new can start")


type TimeoutKind = Literal["inactivity"]


class RunTimeout(Exception):
    """A Run stalled past its inactivity bound. Runs have no elapsed-time bound.

    The message reaches the operator verbatim (toast and ``blockedDetail`` marker), so it is
    built from the configured duration as a plain sentence.
    """

    def __init__(self, kind: TimeoutKind, bound_s: float | None = None) -> None:
        super().__init__(_timeout_message(kind, bound_s))
        self.kind: TimeoutKind = kind


def _fmt_minutes(minutes: float) -> str:
    """Minutes as a whole number when exact, else one decimal. Not ``round()``, whose
    half-to-even (``round(2.5) == 2``) would misstate a bound like 150s."""
    if minutes.is_integer():
        return str(int(minutes))
    return f"{minutes:.1f}"


def count_duration(bound_s: float) -> str:
    """A counted-noun phrase for a duration, e.g. ``2 minutes``/``1 second``."""
    minutes = bound_s / 60
    if minutes >= 1:
        label = _fmt_minutes(minutes)
        return f"{label} {'minute' if label == '1' else 'minutes'}"
    n = max(1, round(bound_s))
    return f"{n} {'second' if n == 1 else 'seconds'}"


def _timeout_message(kind: str, bound_s: float | None) -> str:
    if kind == "inactivity":
        if not bound_s:
            return "no activity for too long"
        return f"no activity for {count_duration(bound_s)}"
    return f"{kind} timeout exceeded"


@dataclass(frozen=True)
class _TellsItsStream(WaitListener):
    """Puts a run's wait for its endpoint on its own stream."""

    run: Run

    @override
    def queued(self, position: int, can_pause: bool) -> None:
        if self.run.endpoint is not None and not self.run.stream.closed:
            name = self.run.endpoint.name
            _ = self.run.emit(RunQueued(position=position, endpoint=name, can_pause=can_pause))

    @override
    def resumed(self) -> None:
        if not self.run.stream.closed:
            _ = self.run.emit(RunDequeued())


def _thread_key(run: Run) -> tuple[str, str] | None:
    return None if run.conversation_id is None else (run.owner_id, run.conversation_id)


def _unstarted(task: asyncio.Task[None]) -> bool:
    coro = task.get_coro()
    return inspect.iscoroutine(coro) and inspect.getcoroutinestate(coro) == inspect.CORO_CREATED


class RunRegistry:
    def __init__(
        self,
        *,
        lanes: LaneLimits | None = None,
        endpoints: EndpointGate | None = None,
        inactivity_timeout_s: float | None = None,
        max_retained: int = 200,
        on_terminal: Callable[[Run], None] | None = None,
    ) -> None:
        self._runs: dict[str, Run] = {}
        # (owner_id, conversation_id) -> its held runs, in `_runs` order.
        self._threads: dict[tuple[str, str], dict[str, Run]] = {}
        self._endpoints: EndpointGate = endpoints or EndpointGate()
        governor = self._endpoints.governor
        self._lanes: LaneGate = LaneGate(lanes, strained=lambda: governor.strain is not None)
        governor.on_strain_change(self._lanes.serve)
        self._inactivity: float | None = inactivity_timeout_s
        self._max_retained: int = max_retained
        # (owner_id, conversation_id) pairs held via `claim`: in-flight requests that may
        # never register a Run but must still block a second mutation on the conversation.
        self._claims: set[tuple[str, str]] = set()
        # Fired once per run at its terminal transition, before the stream closes, so
        # `runs/` needn't import `services/` (app.py composes the emit policy). Synchronous
        # and best-effort: see `_fire_terminal`.
        self._on_terminal: Callable[[Run], None] | None = on_terminal
        self._status_listeners: Callbacks[Run] = Callbacks(
            "runs: a new status", describe=lambda run: f"run {run.id}"
        )
        # One inbox per (owner, conversation), outliving every run on it.
        self._inboxes: dict[tuple[str, str], ConversationInbox] = {}
        self._journal: InboxJournal = NO_JOURNAL
        self._parked_journal: ParkedJournal = NO_PARKED_JOURNAL
        # Runs whose park is on the journal, so ending one that never parked costs no write.
        self._journalled: set[str] = set()
        # Opaque to the substrate: the orchestrator layer files and reads these by run kind.
        self._recomposers: dict[str, object] = {}
        self._restore_checks: dict[str, Callable[[Run], Awaitable[str | None]]] = {}
        self._closing: bool = False
        self._parks_restored: asyncio.Event = asyncio.Event()

    @property
    def parks_restored(self) -> asyncio.Event:
        """Set once the stored parks are back (or the attempt ended), so a holder of a parked
        run's record can tell a live run from an orphan."""
        return self._parks_restored

    @property
    def closing(self) -> bool:
        """Set once shutdown begins: no turn starts from a queued message, so inboxes and
        journal stay as they were for the next boot."""
        return self._closing

    @property
    def endpoints(self) -> EndpointGate:
        return self._endpoints

    @property
    def lanes(self) -> LaneGate:
        return self._lanes

    def make_room(self, run_id: str) -> bool:
        """Have unattended work step aside for a run waiting for its endpoint. False when the
        run isn't waiting or nothing can."""
        return self._endpoints.make_room(run_id)

    def promote(self, run: Run) -> None:
        """Let a run that is still waiting wait as the operator's own, because they have
        written into it. A run already going is left as it is."""
        if self._lanes.promote(run.id) or self._endpoints.waits(run.id):
            run.promoted = True
            self._endpoints.promote(run.id)

    def on_status(self, listener: Callable[[Run], None]) -> None:
        """Call ``listener`` with each run as it is taken on and as it moves to another
        status, and again once an ended one is complete."""
        self._status_listeners.add(listener)

    # --- inboxes --------------------------------------------------------------
    def attach_journal(self, journal: InboxJournal) -> None:
        """Write every inbox through ``journal`` from now on."""
        self._journal = journal
        for inbox in self._inboxes.values():
            inbox.journal = journal

    # --- parked runs ----------------------------------------------------------
    def attach_parked_journal(self, journal: ParkedJournal) -> None:
        """Write every run that parks through ``journal`` from now on."""
        self._parked_journal = journal

    def set_recomposer(self, kind: str, hook: object) -> None:
        """File what rebuilds a parked run of ``kind`` after a restart."""
        self._recomposers[kind] = hook

    def recomposer(self, kind: str) -> object | None:
        return self._recomposers.get(kind)

    def restore_parked(self, run: Run, announcements: Sequence[EventBody]) -> None:
        """Track a run rebuilt from a stored park, in ``awaiting_input``, and replay what it
        was waiting on into its stream. The row is already stored, so it is not rewritten.

        The caller has checked that the conversation has no live run, with no await between
        that check and this call; nothing here re-checks."""
        if run.conversation_id is not None:
            run.inbox = self.inbox(run.conversation_id, run.owner_id)
        self.register(run)
        self._journalled.add(run.id)
        run.on_parked_emit = partial(self._parked_journal.advance, run.id)
        for body in announcements:
            _ = run.emit(body)

    def end_unrestorable(self, run: Run, detail: str) -> None:
        """Record a run from a stored park that cannot be resumed as ended ``blocked``, so
        everything that waits on a run's end hears of it. Its row is dropped."""
        self.register(run)
        self._journalled.add(run.id)
        run.stop_cause = run.stop_cause or StopCause.restart
        self._block_parked(run, detail)

    def set_restore_check(self, kind: str, check: Callable[[Run], Awaitable[str | None]]) -> None:
        """File what vets a restored park of ``kind``: it returns why the park can no longer
        be resumed, or ``None``."""
        self._restore_checks[kind] = check

    async def restore_problem(self, run: Run) -> str | None:
        check = self._restore_checks.get(run.kind)
        return None if check is None else await check(run)

    async def block_parked(self, run_id: str, detail: str, *, cause: StopCause) -> bool:
        """End a parked run ``blocked``: its turn is kept as a stopped one, nothing it
        awaited runs, and the terminal hooks fire as they do for any ending."""
        run = self._runs.get(run_id)
        if run is None or run.status is not RunStatus.awaiting_input:
            return False
        run.stop_cause = run.stop_cause or cause
        self._block_parked(run, detail)
        return True

    def _block_parked(self, run: Run, detail: str) -> None:
        run.block(detail)
        self._flush_park_cancel(run)
        self._forget_park(run.id)
        _ = run.emit(RunEnded(outcome="blocked", detail=detail))
        run.ended_at = now_utc()
        self._fire_terminal(run)
        run.stream.close()
        if run.task is not None and not run.task.done():
            _ = run.task.cancel()

    def _journal_park(self, run: Run) -> bool:
        try:
            stored = self._parked_journal.record(run)
        except Exception:
            logger.exception("runs: could not store the park of run %s", run.id)
            stored = False
        if stored:
            self._journalled.add(run.id)
            run.on_parked_emit = partial(self._parked_journal.advance, run.id)
        return stored

    def _forget_park(self, run_id: str) -> None:
        if run_id in self._journalled:
            self._journalled.discard(run_id)
            self._parked_journal.forget(run_id)

    def inbox(self, conversation_id: str, owner_id: str) -> ConversationInbox:
        """The inbox of ``conversation_id``. Its events go to the live run on the thread."""
        key = (owner_id, conversation_id)
        found = self._inboxes.get(key)
        if found is None:

            def sink(body: EventBody) -> None:
                run = self.active_run_for(conversation_id, owner_id)
                if run is not None and not run.stream.closed:
                    _ = run.emit(body)

            found = ConversationInbox(owner_id, conversation_id, sink=sink, journal=self._journal)
            self._prune_inboxes()
            self._inboxes[key] = found
        return found

    def _prune_inboxes(self) -> None:
        """Drop idle inboxes once there are many. A live or claimed thread's stays, since a
        second inbox would split its queue."""
        if len(self._inboxes) < _INBOXES_KEPT:
            return
        for key, inbox in list(self._inboxes.items()):
            owner_id, conversation_id = key
            if (
                inbox.idle
                and key not in self._claims
                and self.active_run_for(conversation_id, owner_id) is None
            ):
                del self._inboxes[key]

    def inboxes(self) -> list[ConversationInbox]:
        """Every inbox holding something, or waiting on its operator."""
        return [
            inbox
            for inbox in self._inboxes.values()
            if inbox.messages or inbox.waiting_for_operator
        ]

    # --- lookup ---------------------------------------------------------------
    def get(self, run_id: str) -> Run | None:
        return self._runs.get(run_id)

    def list(self, owner_id: str | None = None) -> list[Run]:
        runs = list(self._runs.values())
        if owner_id is not None:
            runs = [r for r in runs if r.owner_id == owner_id]
        return runs

    def active_run_for(self, conversation_id: str, owner_id: str) -> Run | None:
        """The most recent non-terminal run driving ``conversation_id``, if any.

        How a reloading client finds the run to replay: a streaming answer isn't persisted
        until it finishes (its prompt is).
        """
        live = (r for r in self._runs_of(conversation_id, owner_id) if not r.is_terminal)
        return max(live, key=lambda r: r.created_at, default=None)

    def latest_run_for(self, conversation_id: str, owner_id: str) -> Run | None:
        """The most recent run on ``conversation_id``, live or ended, that is still held."""
        runs = self._runs_of(conversation_id, owner_id)
        return max(runs, key=lambda r: r.created_at, default=None)

    def _runs_of(self, conversation_id: str, owner_id: str) -> Iterable[Run]:
        return self._threads.get((owner_id, conversation_id), {}).values()

    def busy(self, owner_id: str) -> bool:
        """Whether any of the owner's runs is live or about to start."""
        return any(key[0] == owner_id for key in self._claims) or any(
            r.owner_id == owner_id and not r.is_terminal for r in self._runs.values()
        )

    def working(self, owner_id: str) -> bool:
        """As :meth:`busy`, but a run parked on the operator doesn't count: it can stay that
        way across restarts, and background work mustn't wait on an answer."""
        return any(key[0] == owner_id for key in self._claims) or any(
            r.owner_id == owner_id and not r.is_terminal and not r.is_parked
            for r in self._runs.values()
        )

    # --- claim (pre-submit / pre-mutation mutual exclusion) --------------------
    def claim(self, conversation_id: str, owner_id: str) -> None:
        """Check-and-claim ``conversation_id`` for a request about to reposition the active
        leaf (regenerate/edit/rewind/switch-version/purging delete) or submit a run, with
        its own ``await``s still ahead.

        Synchronous, so two near-simultaneous callers can't both pass; the first wins.
        Raises :class:`ConversationBusyError` if a live run drives the conversation or
        another request holds the claim.

        The caller must `release` in a ``finally`` covering every exit path, or the
        conversation stays "busy" forever.
        """
        key = (owner_id, conversation_id)
        if key in self._claims or self.active_run_for(conversation_id, owner_id) is not None:
            raise ConversationBusyError(conversation_id)
        self._claims.add(key)

    def release(self, conversation_id: str, owner_id: str) -> None:
        """Release a claim taken by `claim`; idempotent, even if `claim` raised."""
        self._claims.discard((owner_id, conversation_id))

    def release_and_kick(
        self, conversation_id: str, owner_id: str, dispatcher: InboxDispatch | None
    ) -> None:
        """Release a claim; one that started no run leaves whatever queued behind it to the
        inbox dispatcher."""
        self.release(conversation_id, owner_id)
        if dispatcher is not None and self.active_run_for(conversation_id, owner_id) is None:
            dispatcher.kick(owner_id, conversation_id)

    # --- launch ---------------------------------------------------------------
    def register(self, run: Run) -> None:
        """Track an already-built run without launching a task for it."""
        self._index(run)
        run.on_status = self._status_listeners.fire
        self._status_listeners.fire(run)

    def _index(self, run: Run) -> None:
        replaced = self._runs.get(run.id)
        self._runs[run.id] = run
        key = _thread_key(run)
        moved = False
        if replaced is not None and _thread_key(replaced) != key:
            moved = True
            self._unindex(replaced)
        if key is None:
            return
        if moved:
            # The id keeps its place in `_runs`, so appending it would misorder the bucket.
            self._threads[key] = {i: r for i, r in self._runs.items() if _thread_key(r) == key}
        else:
            self._threads.setdefault(key, {})[run.id] = run

    def _unindex(self, run: Run) -> None:
        key = _thread_key(run)
        if key is None:
            return
        held = self._threads.get(key, {})
        _ = held.pop(run.id, None)
        if not held:
            _ = self._threads.pop(key, None)

    def submit(
        self,
        *,
        kind: str,
        owner_id: str,
        orchestrator: Orchestrator,
        run_id: str | None = None,
        conversation_id: str | None = None,
        endpoint: Endpoint | None = None,
        inactivity_timeout_s: float | None | Unset = UNSET,
        takes_messages: bool = True,
    ) -> Run:
        if self._closing:
            raise ShuttingDownError
        # No ``await`` between this check and registering, closing the race a caller's own
        # pre-submit guard can't: two requests that saw no active run can both reach here.
        if conversation_id is not None and (
            self.active_run_for(conversation_id, owner_id) is not None
        ):
            raise ConversationBusyError(conversation_id)
        run = Run(
            id=run_id or uuid4().hex,
            kind=kind,
            owner_id=owner_id,
            conversation_id=conversation_id,
            endpoint=endpoint,
            stream=RunStream(),
            takes_messages=takes_messages,
        )
        if conversation_id is not None:
            run.inbox = self.inbox(conversation_id, owner_id)
        self.register(run)
        self._evict_old()
        idle = self._inactivity if inactivity_timeout_s is UNSET else inactivity_timeout_s
        run.task = asyncio.create_task(
            self._execute(run, orchestrator, idle),
            name=f"run:{run.id}",
        )
        return run

    async def cancel(self, run_id: str, *, cause: StopCause | None = None) -> bool:
        """Request cancellation, by ``cause`` unless the run already names who stopped it.

        Armed twice: ``run.cancel_requested`` is a flag the orchestrator checks at its
        next step boundary (``agent/turn.py``), and ``task.cancel()`` is the immediate
        backstop.

        Idempotent: a running run stays ``running`` until its ``CancelledError`` lands on a
        later loop tick, and ``cancel_requested`` already being set means a cancel is in
        flight, so a repeat must not re-flush or re-persist.
        """
        run = self._runs.get(run_id)
        if run is None or run.is_terminal:
            return False
        if run.stop_cause is None:
            # Before the flush, which words the turn's unfinished calls by it.
            run.stop_cause = cause
        if run.status is RunStatus.awaiting_input:
            # Parked: no task to interrupt, but its persistence is otherwise recorded only
            # on resume, so flush first (`_flush_park_cancel`) or the prompt and completed
            # tool calls are dropped.
            run.cancel_requested = True
            run.move_to(RunStatus.cancelled)
            self._flush_park_cancel(run)
            self._forget_park(run.id)
            _ = run.emit(RunEnded(outcome="cancelled"))
            run.ended_at = now_utc()
            self._fire_terminal(run)
            run.stream.close()
            # Between `park()` and the orchestrator's return the task still unwinds (settling
            # the namer); interrupt it or it resumes into an already-finalized run.
            if run.task is not None and not run.task.done():
                _ = run.task.cancel()
            return True
        if run.cancel_requested:
            # Already flushed and cancelled; don't repeat the non-idempotent flush.
            return True
        run.cancel_requested = True
        self._flush_cancel(run)
        # A task cancelled before its first step never runs, so `_execute` could not end the
        # run; left alone, it sees the request as it starts.
        if run.task is not None and not _unstarted(run.task):
            _ = run.task.cancel()
        return True

    async def shutdown(self, timeout_s: float = 5.0) -> None:
        """Cancel every live unparked run and wait up to ``timeout_s`` for them to unwind.

        Registered last in the app lifecycle so it stops first: orchestrators write through
        stores (above all the write-behind drainer), and a submit onto a stopped drainer is
        discarded silently. Cancelling here runs each turn's pre-cancel flush while the
        stores are live.

        A run parked on the operator is left as is (no flush, no ``run.ended``) and its park
        is stored at the stream position it ends on, for the next process. One still
        unwinding into its park is waited for so the park is journalled before the stores
        stop. A park that can't be stored is cancelled like a running turn.
        """
        self._closing = True
        live = [run for run in self._runs.values() if not run.is_terminal and not run.is_parked]
        for run in live:
            _ = await self.cancel(run.id, cause=StopCause.shutdown)
        unwinding = [
            run.task
            for run in self._runs.values()
            if run.is_parked and run.task is not None and not run.task.done()
        ]
        pending = [
            *(run.task for run in live if run.task is not None and not run.task.done()),
            *unwinding,
        ]
        if pending:
            _, stuck = await asyncio.wait(pending, timeout=timeout_s)
            if stuck:
                logger.warning("runs: %d run(s) still unwinding after %.1fs", len(stuck), timeout_s)
        # A park is kept only if its row is queued, at the stream position it ends on;
        # any other parked run is cancelled, which persists its turn.
        for run in list(self._runs.values()):
            if run.status is RunStatus.awaiting_input and not self._journal_park(run):
                self._forget_park(run.id)
                _ = await self.cancel(run.id, cause=StopCause.shutdown)
        # Afterwork writes through the same stores, so it stops while they are still live.
        afterwork = [task for run in self._runs.values() for task in run.afterwork]
        for task in afterwork:
            _ = task.cancel()
        if afterwork:
            _ = await asyncio.wait(afterwork, timeout=STOP_TIMEOUT_S)

    async def settle_afterwork(
        self, conversation_id: str, owner_id: str, timeout_s: float | None = None
    ) -> None:
        """Wait, at most ``timeout_s``, for work this conversation's runs left running."""
        afterwork = [
            task for run in self._runs_of(conversation_id, owner_id) for task in run.afterwork
        ]
        if afterwork:
            _ = await asyncio.wait(afterwork, timeout=timeout_s)

    async def resume(
        self,
        run_id: str,
        orchestrator: Orchestrator,
        *,
        inactivity_timeout_s: float | None | Unset = UNSET,
    ) -> Run | None:
        """Continue a parked run with a fresh orchestrator on the same Run and stream (no new
        ``run.started``), under fresh bounds."""
        run = self._runs.get(run_id)
        if run is None or run.status is not RunStatus.awaiting_input:
            return None
        # The parked task must exit before status changes, or it could wake and wrongly finalize.
        if run.task is not None:
            with suppress(asyncio.CancelledError):
                await run.task
        if run.status is not RunStatus.awaiting_input:
            return None  # cancelled (or already resumed) while we waited
        run.move_to(RunStatus.queued)
        self._forget_park(run.id)
        idle = self._inactivity if inactivity_timeout_s is UNSET else inactivity_timeout_s
        run.task = asyncio.create_task(
            self._execute(run, orchestrator, idle, resuming=True),
            name=f"run:{run.id}:resume",
        )
        return run

    # --- execution ------------------------------------------------------------
    async def _execute(
        self,
        run: Run,
        orchestrator: Orchestrator,
        inactivity: float | None,
        *,
        resuming: bool = False,
    ) -> None:
        # Never reset: this coroutine is the task's whole body, so the value ends with it.
        _ = current_run.set(run)
        try:
            if run.cancel_requested:
                raise asyncio.CancelledError
            # Waits ``queued`` in the run's own lane, so a saturated lane never holds up
            # another, then for its model endpoint (`runs/endpoint_gate.py`).
            async with (
                self._lanes.slot(run.kind, run_id=run.id),
                self._endpoints.lease(
                    run.endpoint,
                    run.kind,
                    run_id=run.id,
                    attended=run.promoted,
                    listener=_TellsItsStream(run),
                ),
            ):
                run.move_to(RunStatus.running)
                run.touch()
                if not resuming:
                    run.started_at = now_utc()
                    _ = run.emit(RunStarted(run_id=run.id, kind=run.kind))
                await self._supervise(run, orchestrator, inactivity)
                if run.is_parked:
                    # Stream stays open and the slot frees; resume or cancel comes out of band.
                    _ = self._journal_park(run)
                    return
                if not run.is_terminal:
                    run.move_to(RunStatus.done)
                self._emit_metrics(run)
                self._emit(run, _ended(run))
        except RunTimeout as timeout:
            # Ends like a usage-limit stop (LimitNotice + blocked RunEnded), not RunError:
            # a timeout is an expected bound, rendered as a toast and a persistent marker.
            self._emit(run, LimitNotice(limit="time", message=str(timeout)))
            parked = run.status is RunStatus.awaiting_input
            run.block(str(timeout))
            run.end_code = timeout.kind
            # A stalled sub-agent then reports `blocked (stalled)`, recoverable, not `failed`.
            # A stop already under way keeps its own cause.
            if run.stop_cause is None:
                run.stop_cause = StopCause.time_limit
            if parked:
                # Tripped after the park but before the task unwound: persistence was
                # deferred to a resume that won't happen and `on_timeout` is already
                # disarmed, so the whole turn would be dropped.
                self._flush_park_cancel(run)
            self._emit_metrics(run)
            self._emit(run, _ended(run))
        except asyncio.CancelledError:
            # Recorded as a terminal state rather than propagated, on purpose.
            run.move_to(RunStatus.cancelled)
            self._emit_metrics(run)
            self._emit(run, RunEnded(outcome="cancelled"))
        except Exception as exc:  # orchestrator failures are terminal, not fatal
            logger.warning("run %s failed", run.id, exc_info=True)
            run.error = str(exc)
            run.move_to(RunStatus.error)
            run.stop_cause = run.stop_cause or StopCause.error
            self._emit_metrics(run)
            self._emit(run, RunError(message=str(exc), kind=type(exc).__name__))
        finally:
            # A parked run keeps its stream open. A closed stream means a concurrent
            # `cancel` already finalized it (see `_emit`), so don't fire twice.
            if run.is_terminal:
                self._forget_park(run.id)
            if run.is_terminal and not run.stream.closed:
                run.ended_at = run.ended_at or now_utc()
                self._fire_terminal(run)
                run.stream.close()

    @classmethod
    def _emit_metrics(cls, run: Run) -> None:
        """The metrics frame preceding a closing frame, when the run measured anything.

        Every terminal path reports what was spent, including stopped or failed turns. A run
        that measured nothing emits no frame: the client reads a frame as the thread's
        authoritative state, so an empty one would blank the meter and zero the stats."""
        if run.metrics is not None:
            cls._emit(run, run.metrics)

    @staticmethod
    def _emit(run: Run, body: EventBody) -> None:
        """Emit a lifecycle frame unless the stream is closed.

        A parked run is visible while its task unwinds, so `cancel`'s parked branch can close
        the stream under this coroutine; emitting then would raise, flip ``cancelled`` to
        ``error`` and fire the terminal hook twice.
        """
        if not run.stream.closed:
            _ = run.emit(body)

    async def _supervise(
        self,
        run: Run,
        orchestrator: Orchestrator,
        inactivity: float | None,
    ) -> None:
        """Run the orchestrator under the inactivity bound."""
        # So `Run.keepalive` beats inside the bound instead of a fixed interval.
        run.inactivity_timeout_s = inactivity
        if not inactivity:
            await orchestrator(run)
            return

        loop = asyncio.get_running_loop()
        main = asyncio.ensure_future(orchestrator(run))
        try:
            while True:
                timeout = run.last_activity_mono + inactivity - loop.time()
                done, _ = await asyncio.wait({main}, timeout=max(0.0, timeout))
                if main in done:
                    main.result()  # propagate any orchestrator exception
                    return
                if loop.time() >= run.last_activity_mono + inactivity:
                    timeout_exc = RunTimeout("inactivity", inactivity)
                    self._flush_timeout(run, str(timeout_exc))
                    raise timeout_exc
        finally:
            if not main.done():
                _ = main.cancel()
                with suppress(asyncio.CancelledError):
                    await main

    @staticmethod
    def _flush_timeout(run: Run, message: str) -> None:
        """Let the orchestrator persist its partial state before ``_supervise``'s ``finally``
        force-cancels its task; otherwise a bound reports 'blocked' yet drops the turn and
        the prompt on reload, since cancellation pre-empts its finalize. The task is
        suspended, so reading its state is race-free. Best-effort: a raising hook must not
        stop the bound. ``message`` is ``str(RunTimeout)``, the single place a bound's
        ``kind`` becomes words."""
        if run.on_timeout is None:
            return
        with suppress(Exception):
            run.on_timeout(message)

    @staticmethod
    def _flush_park_cancel(run: Run) -> None:
        """The pre-cancel flush for a parked run. Its persistence is otherwise deferred to a
        resume (`agent.finalize.finalize`'s parked branch), so cancelling would drop the
        turn and prompt. Called after `run.status` is already `cancelled`, so finalize
        persists instead of wiring resume context. Best-effort: a raising hook must not
        stop the cancel."""
        if run.on_park_cancel is None:
            return
        try:
            run.on_park_cancel()
        except Exception:
            logger.warning("runs: the parked turn of run %s was not written", run.id, exc_info=True)

    @staticmethod
    def _flush_cancel(run: Run) -> None:
        """The pre-cancel flush (as ``_flush_timeout``) before ``task.cancel()``, so a manual
        Stop doesn't drop the turn. Called from this coroutine while the run's task is
        suspended, so reading its state is race-free. It must only persist, never touch
        ``run.status``: ``_execute``'s ``CancelledError`` handler sets ``cancelled`` once the
        cancellation lands. Best-effort: a raising hook must not stop the cancel."""
        if run.on_cancel is None:
            return
        with suppress(Exception):
            run.on_cancel()

    def _fire_terminal(self, run: Run) -> None:
        """Invoke ``on_terminal`` once, synchronously, before the stream closes so it reads an
        accurate ``run.stream.watcher_count`` (see that property). Exceptions are logged
        and swallowed: they must not affect the already-decided outcome."""
        self._status_listeners.fire(run)
        self._note_stop(run)
        if self._on_terminal is None:
            return
        try:
            self._on_terminal(run)
        except Exception:
            logger.exception("runs: on_terminal hook failed for run %s", run.id)

    def _note_stop(self, run: Run) -> None:
        """Tell the thread's next turn that this one was cut short, and by whom. A deleted
        thread has no next turn, and looking up its inbox would bring one back."""
        stopped = run.status in (RunStatus.cancelled, RunStatus.blocked, RunStatus.error)
        if not stopped or run.conversation_id is None or run.stop_cause is StopCause.deleted:
            return
        if not is_chat_turn(run.kind):
            # A fold is no turn of the model's, so its ending has nothing to tell the next.
            return
        detail = None
        if run.status is RunStatus.error and run.error:
            # An error's text can quote what a server or a page sent.
            detail = wrap_untrusted(plain_error(run.error), source="the error that ended it")
        if run.status is RunStatus.blocked and run.detail:
            detail = run.detail.removeprefix("stopped: ")
        self.inbox(run.conversation_id, run.owner_id).note_stop(run.stop_cause, detail)

    def _evict_old(self) -> None:
        """Bound memory: drop the oldest terminal runs past the retention cap. A run with
        afterwork still going is kept, since it holds the only reference to that work."""
        terminal = [r for r in self._runs.values() if r.is_terminal and not r.afterwork]
        overflow = len(terminal) - self._max_retained
        if overflow <= 0:
            return
        terminal.sort(key=lambda r: r.ended_at or r.created_at)
        for run in terminal[:overflow]:
            _ = self._runs.pop(run.id, None)
            self._unindex(run)
