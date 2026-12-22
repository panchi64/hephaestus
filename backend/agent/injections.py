"""Saying out loud what the chassis put in front of the model.

Every turn carries text the operator never wrote and never sees: the project's own
`CLAUDE.md`, the skill catalog, the task list, today's date, whatever a manifest
contributes. The context gauge has always been able to say what those *cost* — that is
``services.context_budget`` — and has never been able to say what they *said*. Those are
different questions, and only the second one accounts for a model that behaves as though
it had been told something nobody in the thread told it.

So each contribution is announced on the run's own stream as it is assembled, ahead of
the work it shaped. The event is deliberately not a tool call and must not render as one:
a tool call is the model reaching out, and this is the chassis reaching in.

**Two seams, because the engine has two.** An ``InstructionProvider`` resolves inside the
library while a request is assembled, so it is read back off that request through the
``AnnounceInjections`` capability — the same public hook ``agent.overhead`` measures from,
and for the same reason: that is where the brief exists as *parts* with the name each was
contributed under. A ``PromptContextProvider`` resolves in the engine before the agent
starts, so the engine announces it directly. Both land in one event type, distinguished by
``placement``, because the operator's question is "what was I not shown", not "which of
our two registration seams delivered it". ``agent/state.py`` announces what it states.

**Announced once per turn, per distinct text.** The instruction hook fires on every model
request, so a five-step turn resolves the same brief five times; repeating it would bury
the turn's real work under a fivefold echo of its preamble. What is *not* deduplicated is
a contributor whose text changed mid-turn — a task list that grew a task genuinely is
a new injection, and seeing it arrive is the point.

**A standing block is announced once per thread until it changes.** The named
instruction providers (the date, the skill and memory catalogs) and the manifests' prompt
contexts resolve to the same text turn after turn; a row for each on every message is
noise. :data:`LEDGER` keeps, per thread and contributor, the digest last announced, so
the date shows once a day and a task list shows when it changes. The rows ride only the
live stream, so the ledger forgets a thread whenever its rows leave the operator's view: a
fresh page load (the client says so on its send), a regenerate or an edit. It is in memory
only, so after a restart each block is announced once more. Per-turn blocks (a command's
expansion, file references, the stop notice) are always announced.

**The dedup key is a digest, never the block itself.** The capability lives as long as the
agent does — and a turn parked for approval holds it for as long as the operator takes to
answer — so a key built from the full text would pin one retained copy of every distinct
brief for that whole time, a repo brief being budgeted at 64KB. A digest answers the only
question the key is asked (has this exact text already been announced) at a fixed
thirty-odd bytes.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import override

from pydantic_ai import InstructionPart, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.models import ModelRequestContext

from core.text import CHARS_PER_TOKEN_PROSE, truncate_on_boundary
from runs import INJECTED_TEXT_LIMIT, ContextInjected, InjectionPlacement, Run
from tools.deps import RunDeps

from .emit import ChassisEvent, is_side_run


def contributor_id(provider: Callable[..., object]) -> str:
    """The slug a provider's contribution is filed under — its own name, minus the
    suffix the convention gives it (``skill_catalog_instructions`` → ``skill_catalog``,
    ``tasks_context`` → ``tasks``).

    Handed to ``agent.instructions(name=…)``, so it becomes the name the library stamps
    on the part this provider resolves to, the row ``agent/overhead.py`` reports, and the
    ``contributor`` on the event below. One derivation, so the gauge's breakdown and the
    work log's injection row can never name the same block differently.

    Derived rather than declared because a provider is a plain callable and giving every
    manifest a label field would be ceremony for a readout row. A rename therefore renames
    the row, which is the honest failure: the client de-slugs whatever it is given, so the
    worst case is a row reading "Skill catalog" instead of "Skills" — never a wrong number.
    """
    name = getattr(provider, "__name__", "") or "instructions"
    stripped = name.strip("_").removeprefix("instructions_")
    for suffix in ("_instructions", "_context"):
        stripped = stripped.removesuffix(suffix)
    return stripped or "base"


def injected_tokens(text: str) -> int:
    """A contribution's size, on the prose rate the composition readout already uses.

    Prose rather than the JSON rate: these blocks land in the standing brief as English,
    so counting them at the brief's own rate is what keeps an injection row and the gauge
    segment it belongs to from disagreeing about the same text. Coarse either way — every
    surface renders it with a `~`."""
    return round(len(text) / CHARS_PER_TOKEN_PROSE)


def injection_body(contributor: str, text: str, placement: InjectionPlacement) -> ContextInjected:
    """One contribution, as the event body the operator's stream carries.

    Built here rather than at each of the two delivery points, because there are two:
    the capability below emits it through the run's own event stream, and the engine
    emits it directly for a ``PromptContextProvider`` that resolves before the agent
    starts and so has a ``Run`` but no ``RunContext``. One derivation, so the two paths
    cannot describe the same block differently.

    ``tokens`` is measured over the whole block, before the wire cap is applied, so a
    truncated preview never understates what the turn actually paid for it."""
    body = truncate_on_boundary(text, INJECTED_TEXT_LIMIT)
    return ContextInjected(
        contributor=contributor,
        placement=placement,
        tokens=injected_tokens(text),
        text=body,
        truncated=len(body) < len(text),
    )


class InjectionLedger:
    """The digest of the block each thread was last shown from each standing contributor."""

    def __init__(self, limit: int = 4096) -> None:
        self._limit: int = limit
        self._last: OrderedDict[tuple[str, str], str] = OrderedDict()

    def changed(self, thread: str, contributor: str, text: str) -> bool:
        """Whether ``text`` differs from what ``thread`` was last shown, recording it."""
        key = (thread, contributor)
        digest = _digest(text)
        unchanged = self._last.get(key) == digest
        self._last[key] = digest
        self._last.move_to_end(key)
        while len(self._last) > self._limit:
            _ = self._last.popitem(last=False)
        return not unchanged

    def forget(self, thread: str) -> None:
        """Drop what ``thread`` was shown, so its next turn announces every block again."""
        for key in [key for key in self._last if key[0] == thread]:
            del self._last[key]


LEDGER = InjectionLedger()


def new_to_thread(thread: str | None, body: ContextInjected) -> bool:
    """Whether a standing block is worth a row: always outside a thread."""
    return thread is None or LEDGER.changed(thread, body.contributor, body.text)


def announce_injection(
    run: Run,
    contributor: str,
    text: str,
    placement: InjectionPlacement,
    *,
    standing: bool = False,
) -> None:
    """Put one contribution on the run's stream directly — the pre-run path, for a
    contributor that resolves before the agent exists to emit through. A ``standing``
    block is skipped when the thread was already shown this text."""
    body = injection_body(contributor, text, placement)
    if standing and not new_to_thread(run.conversation_id, body):
        return
    _ = run.emit(body)


@dataclass
class AnnounceInjections[DepsT = object](AbstractCapability[DepsT]):
    """Announce the standing brief's named contributors as each request goes out.

    A capability rather than a wrapper around every provider for the reason
    :class:`agent.overhead.MeasureOverhead` is one: the hook is the only place the brief
    exists as parts carrying the name each was contributed under. A shim per provider
    would have to be installed by whoever registers them and would miss the two the engine
    registers itself.

    **Unnamed parts are not announced.** Those are our own literal instructions and the
    separators the library joins parts with — the fixed brief, identical on every turn of
    every thread, which the gauge already reports as ``base``. A row for it in every work
    log would be the one injection the operator can neither act on nor switch off.

    Observes only: the request context is returned exactly as it arrived.
    """

    #: Named rather than left to the library's auto-minted handle, which differs per run.
    #: An id is how two instances of the same capability are recognised as one thing to
    #: merge, and how anything outside the run can name this one at all.
    id: str | None = "announce_injections"

    #: Contributor and a digest of the text already announced on this turn — see the
    #: module docstring on why the text is part of the key, and why only its digest is.
    seen: set[tuple[str, str]] = field(default_factory=set)

    @override
    async def before_model_request(
        self, ctx: RunContext[DepsT], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        # A side run (the compaction summary) sends the same brief on the same agent, and
        # its stream reaches nobody — marking the parts seen there would leave the turn's
        # own first request announcing nothing.
        if is_side_run(ctx.metadata):
            return request_context
        thread = ctx.deps.conversation_id if isinstance(ctx.deps, RunDeps) else None
        parts = request_context.model_request_parameters.instruction_parts
        for body in self.announce(parts, thread):
            _ = await ctx.emit(ChassisEvent(body=body))
        return request_context

    def announce(
        self, parts: list[InstructionPart] | None, thread: str | None = None
    ) -> list[ContextInjected]:
        """The bodies for the parts not yet announced on this turn, nor shown to ``thread``
        unchanged, in brief order."""
        bodies: list[ContextInjected] = []
        for part in parts or ():
            name = part.id.name if part.id is not None else None
            if not name or not part.content:
                continue
            key = (name, _digest(part.content))
            if key in self.seen:
                continue
            self.seen.add(key)
            body = injection_body(name, part.content, "instructions")
            if new_to_thread(thread, body):
                bodies.append(body)
        return bodies


def _digest(text: str) -> str:
    """A short content fingerprint for the dedup key. BLAKE2b truncated to 128 bits:
    this decides whether the operator sees a duplicate row, not whether anything is
    trusted, and a collision at that width will not happen before the heat death."""
    return hashlib.blake2b(text.encode("utf-8"), digest_size=16).hexdigest()
