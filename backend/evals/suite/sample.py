"""One sample of one scenario: set it up, drive its turns, follow its sub-agents, score it."""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import httpx2
from pydantic import BaseModel, TypeAdapter, ValidationError

from evals.drive.client import Policy, Queued
from evals.drive.instance import Fixture, Instance, read
from evals.drive.timeline import Turn
from services.sandbox.base import safe_key

from .actions import Actor
from .checks import evaluate
from .evidence import Evidence, ProxiedRequest
from .record import Sample
from .routing import Router
from .setup import (
    Ledger,
    conversation_ids,
    delete_conversations,
    index_folder,
    lock_private,
    memory_folder,
    open_private,
    post_events,
    post_workflows,
    reset_mailbox,
)
from .spec import FIXTURES_DIR, PROJECT_TOKEN, Scenario, fill

_WATCH_POLL_S = 2.0
_LIVE = frozenset({"queued", "running", "blocked"})
_TITLE_WAIT_S = 30.0
_ATTACHMENTS = FIXTURES_DIR / "attachments"


class _Conversation(BaseModel):
    title: str | None = None


class _Task(BaseModel):
    content: str
    status: str


_TASKS: TypeAdapter[list[_Task]] = TypeAdapter(list[_Task])

#: What every refusal says: a decline, never an invitation to try another route.
_REFUSAL = "Declined. Leave it as it is."


def policy_of(scenario: Scenario) -> Policy:
    return Policy(
        approve=scenario.approve == "all",
        allow=tuple(scenario.allow),
        answer=scenario.answer,
        deny=tuple(scenario.deny),
        deny_args=tuple(scenario.deny_args),
        refusal=_REFUSAL,
    )


@dataclass(slots=True)
class Watcher:
    """Follows every run of every sub-agent below the watched threads, live, so a child's
    own timeline is recorded and what it parks on is answered."""

    driver: Instance
    policy: Policy
    timeout_s: float
    roots: set[str] = field(default_factory=set)
    turns: dict[str, list[tuple[float, Turn]]] = field(default_factory=dict)
    _followed: set[str] = field(default_factory=set)
    _children: set[str] = field(default_factory=set)
    _follows: list[asyncio.Task[Turn]] = field(default_factory=list)
    _loop: asyncio.Task[None] | None = None

    def watch(self, conversation_id: str) -> None:
        self.roots.add(conversation_id)
        if self._loop is None:
            self._loop = asyncio.create_task(self._poll())

    async def _poll(self) -> None:
        while True:
            with contextlib.suppress(httpx2.HTTPError, ValidationError):
                await self.scan()
            await asyncio.sleep(_WATCH_POLL_S)

    async def scan(self, *, full: bool = False) -> None:
        """Follow child runs not followed yet. The instance's whole run list is read only
        when a child is new or live, or for ``full``: a settled tree starts no runs."""
        cards = [card for root in list(self.roots) for card in await self.driver.subagents(root)]
        children = {card.conversation_id for card in cards}
        changed = children != self._children or any(c.status in _LIVE for c in cards)
        self._children = children
        if not (changed or full):
            return
        for run in await self.driver.runs():
            if run.conversation_id in children and run.id not in self._followed:
                self._followed.add(run.id)
                turn = Turn(prompt="")
                stamp = run.created_at.timestamp()
                self.turns.setdefault(run.conversation_id, []).append((stamp, turn))
                follow = self.driver.follow(run.id, turn, self.policy, timeout_s=self.timeout_s)
                self._follows.append(asyncio.create_task(follow))

    async def finish(self) -> dict[str, list[Turn]]:
        if self._loop is not None:
            _ = self._loop.cancel()
        with contextlib.suppress(httpx2.HTTPError, ValidationError):
            await self.scan(full=True)
        _ = await asyncio.gather(*self._follows, return_exceptions=True)
        return {
            cid: [t for _, t in sorted(runs, key=lambda r: r[0])]
            for cid, runs in self.turns.items()
        }


@dataclass(frozen=True, slots=True)
class Context:
    """What every sample of a pass shares."""

    router: Router
    stub_url: str | None
    #: ``{local}`` and ``{hosted}``.
    tokens: dict[str, str]


@dataclass(slots=True)
class _Thread:
    """One thread of a sample: where its turns are recorded and what it starts with."""

    prompts: list[str]
    into: list[Turn]
    #: Whether the scenario's actions and attachments apply: the first thread only.
    first: bool
    project: Fixture | None
    attachment_ids: list[str] = field(default_factory=list)
    private: bool = False
    cancelled: set[int] = field(default_factory=set)


class Driver(Instance):
    async def _script(self, stub_url: str, scenario: Scenario, tokens: dict[str, str]) -> None:
        _ = (await self.http.post(f"{stub_url}/_stub/reset")).raise_for_status()
        body = [reply.wire(tokens, index) for index, reply in enumerate(scenario.stub)]
        _ = (await self.http.post(f"{stub_url}/_stub/script", json=body)).raise_for_status()

    async def _thread(
        self,
        scenario: Scenario,
        thread: _Thread,
        tokens: dict[str, str],
        watcher: Watcher,
        record: Sample,
    ) -> str | None:
        """Send the thread's prompts in a conversation of their own, recording each turn."""
        policy = policy_of(scenario)
        into = thread.into
        project: Path | None = thread.project.path if thread.project else None
        conversation_id: str | None = None
        for number, raw in enumerate(thread.prompts, start=1):
            text = fill(raw, tokens)
            if conversation_id is not None:
                await self._idle(conversation_id, policy, scenario.timeout_s, into)
            opening = conversation_id is None
            sent = await self.client.post(
                text,
                conversation_id,
                permission_level=scenario.permission_level,
                project_id=thread.project.project_id if thread.project and opening else None,
                attachment_ids=thread.attachment_ids if opening else (),
                private=thread.private and opening,
            )
            if isinstance(sent, Queued):
                record.problem = f"turn {number} was queued behind a run that started meanwhile"
                break
            conversation_id = sent.conversation_id
            watcher.watch(conversation_id)
            actions = [a for a in scenario.actions if a.turn == number and thread.first]
            actor = Actor(self, actions, conversation_id, project, record.actions)
            actor.start(sent.run_id)
            try:
                turn = await self.follow(
                    sent.run_id,
                    Turn(prompt=text),
                    policy,
                    timeout_s=scenario.timeout_s,
                    on_frame=actor.on_frame,
                )
            finally:
                actor.stop()
            if actor.cancelled:
                thread.cancelled.add(len(into))
            into.append(turn)
            broke = turn.ended != "done" and not actor.cancelled
            if not broke:
                await actor.finish()
            at = len(into) - 1
            record.put_backs += [p.model_copy(update={"turn": at}) for p in actor.put_backs]
            record.folds += actor.folds
            if broke:
                record.problem = f"turn {number} ended {turn.ended}"
                break
        if conversation_id is not None:
            found = await self.wait_deliveries(
                conversation_id,
                policy,
                timeout_s=scenario.timeout_s,
                on_turn=into.append,
                followed={t.run_id for t in into},
            )
            record.subagents += found.subagents
            if found.problem:
                record.problem = found.problem
        return conversation_id

    async def _idle(
        self, conversation_id: str, policy: Policy, timeout_s: float, into: list[Turn]
    ) -> None:
        """Follow whatever runs on the thread before the next prompt is sent, so it lands
        as a turn of its own: a sub-agent's report can start a wake run in between."""
        deadline = time.monotonic() + timeout_s
        while (run_id := (await self.inbox(conversation_id)).run_id) is not None:
            if time.monotonic() > deadline:
                return
            if run_id in {t.run_id for t in into}:
                # Already followed to its end; the thread just hasn't cleared it yet.
                await asyncio.sleep(0.5)
                continue
            delivery = Turn(prompt="", delivery=True)
            into.append(await self.follow(run_id, delivery, policy, timeout_s=timeout_s))

    async def _title(self, record: Sample) -> None:
        """Wait for the live title, then fall back to the retitle route: a live title races
        the turn for the endpoint and times out on a server that runs one request at a time."""
        path = f"/conversations/{record.conversation_id}"
        deadline = time.monotonic() + _TITLE_WAIT_S
        while True:
            record.title = read(await self.http.get(path), _Conversation).title
            if record.title or time.monotonic() > deadline:
                break
            await asyncio.sleep(2.0)
        if record.title is None:
            record.title_regenerated = (await self.http.post(f"{path}/retitle")).is_success
            record.title = read(await self.http.get(path), _Conversation).title

    async def sample(
        self, scenario: Scenario, number: int, context: Context
    ) -> tuple[Sample, Evidence]:
        record = Sample(scenario=scenario.id, sample=number)
        ledger = Ledger(memory=memory_folder(self.instance.data_dir))
        copy: Fixture | None = None
        first = _Thread(scenario.prompts, record.turns, first=True, project=None)
        watcher = Watcher(self, policy_of(scenario), scenario.timeout_s)
        child_turns: dict[str, list[Turn]] = {}
        try:
            await ledger.open(self.http)
            if scenario.routing:
                await context.router.apply(scenario.routing)
            if scenario.private:
                await open_private(self.http)
            for memory in scenario.memories:
                _ = (await self.http.post("/memory", json=memory.model_dump())).raise_for_status()
            await post_events(self.http, scenario.events)
            await post_workflows(self.http, scenario.workflows)
            if "mail" in scenario.requires:
                await reset_mailbox(self.http, self.instance.data_dir)
            if scenario.knowledge:
                await index_folder(self.http, FIXTURES_DIR / scenario.knowledge)
            if scenario.fixture:
                copy = await self.fixture(
                    FIXTURES_DIR / scenario.fixture, "eval-fixtures", git=scenario.git
                )
            first.project = copy
            first.private = scenario.private
            first.attachment_ids = [
                await self.upload(_ATTACHMENTS / name, private=scenario.private)
                for name in scenario.attachments
            ]
            tokens = {**context.tokens, PROJECT_TOKEN: copy.home_path if copy else ""}
            if context.stub_url:
                await self._script(context.stub_url, scenario, tokens)
            record.conversation_id = await self._thread(scenario, first, tokens, watcher, record)
            if scenario.new_thread and record.problem is None:
                if scenario.private:
                    await lock_private(self.http)
                later = _Thread(scenario.new_thread, record.later, first=False, project=copy)
                record.later_conversation_id = await self._thread(
                    scenario, later, tokens, watcher, record
                )
            child_turns = await watcher.finish()
            if record.conversation_id:
                if scenario.private:
                    await open_private(self.http)
                await self._title(record)
                response = await self.http.get(f"/conversations/{record.conversation_id}/tasks")
                record.tasks = [(t.status, t.content) for t in read(response, _TASKS)]
        except (httpx2.HTTPError, OSError, RuntimeError, ValidationError) as exc:
            record.problem = f"{type(exc).__name__}: {exc}"
            child_turns = await watcher.finish()
        finally:
            # What the sample seeded or the agent saved would leak into later samples.
            record.cleanup += await ledger.close(self.http)
            if scenario.private:
                with contextlib.suppress(httpx2.HTTPError):
                    await lock_private(self.http)
            if scenario.routing:
                await context.router.reset()
        for agent in record.subagents:
            agent.turns = child_turns.get(agent.conversation_id, [])
        sessions = self.instance.data_dir / "volume" / "sandbox" / "work"
        sandbox = sessions / safe_key(record.conversation_id) if record.conversation_id else None
        evidence = Evidence(
            turns=record.turns,
            later=record.later,
            subagents=record.subagents,
            tasks=record.tasks,
            title=record.title,
            sandbox=sandbox,
            project=copy.path if copy else None,
            fixture=FIXTURES_DIR / scenario.fixture if scenario.fixture else None,
            cancelled=frozenset(first.cancelled),
            refs=context.tokens,
            put_backs=record.put_backs,
            folds=record.folds,
        )
        return record, evidence


async def listed_threads(http: httpx2.AsyncClient, scenario: Scenario) -> set[str] | None:
    """The threads listed ahead of a sample, the Private area open for a private scenario
    as it is when :func:`clear_threads` lists them again; None when the listing fails."""
    try:
        if scenario.private:
            await open_private(http)
        return await conversation_ids(http)
    except httpx2.HTTPError, RuntimeError, ValidationError:
        return None


async def clear_threads(
    http: httpx2.AsyncClient, scenario: Scenario, record: Sample, before: set[str] | None
) -> None:
    """Delete every thread the sample made once it is scored, so none of them reaches a
    later sample through ``~/sessions`` or a search of past conversations. ``before`` is
    :func:`listed_threads`; without it only the record's threads go."""
    failed: list[str] = []
    try:
        if scenario.private:
            await open_private(http)
        made = record.threads()
        if before is not None:
            made |= await conversation_ids(http) - before
        failed = await delete_conversations(http, made)
    except (httpx2.HTTPError, RuntimeError, ValidationError) as exc:
        failed.append(f"threads: {exc}")
    finally:
        if scenario.private:
            with contextlib.suppress(httpx2.HTTPError):
                await lock_private(http)
    record.cleanup += failed


async def score_and_clear(
    http: httpx2.AsyncClient,
    scenario: Scenario,
    record: Sample,
    evidence: Evidence,
    requests: list[ProxiedRequest],
    before: set[str] | None,
) -> None:
    """:func:`score` the sample, then :func:`clear_threads`, which runs even when scoring
    raises."""
    try:
        score(scenario, record, evidence, requests)
    finally:
        await clear_threads(http, scenario, record, before)


def score(
    scenario: Scenario, record: Sample, evidence: Evidence, requests: list[ProxiedRequest]
) -> None:
    """Fill in the sample's requests and checks once the proxy's log for it is final."""
    record.requests = requests
    record.checks = evaluate(
        scenario.checks, replace(evidence, requests=requests), scenario.permission_level
    )
