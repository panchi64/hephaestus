"""Shared test helpers: a booted app + client, and an SSE event collector."""

from __future__ import annotations

import asyncio
import os
import tempfile
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, override

import httpx2
from fastapi import FastAPI
from pydantic import JsonValue
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.settings import ModelSettings, ThinkingEffort
from pydantic_ai.toolsets import AbstractToolset

from agent import ParkedTurn
from app import create_app
from core.config import Settings
from harness.manifests._inbox_dispatch import InboxDispatcher
from routes.deps import app_state
from runs import EventBody, Run, RunStream
from services.providers.base import ModelLimits, Provider, ProviderPreset
from services.providers.openai_compat import PROVIDER as OPENAI_COMPAT
from services.reasoning import ModelDescriptor

from ._json import obj, parse_json

if TYPE_CHECKING:
    import pytest

    from agent.factory import TurnAgent
    from routes.chat.thread_composer import ThreadComposer
    from services.approval_grants import ApprovalGrantStore
    from services.endpoint_spec import EndpointSpec
    from services.registry import ModelRegistry, ResolvedModel
    from tools import RunDeps

#: The window the stub provider reports. It lives on the *provider*, not on the
#: ResolvedModel a test builds, because that is where a window comes from in
#: production — see `stub_resolution`.
STUB_CONTEXT_WINDOW = 128_000
_STUB_PROVIDER_ID = "test-stub"


class _StubProvider(Provider):
    """A provider adapter that reports a context window and no other limit.

    A stubbed resolution travels the real discovery path (provider lookup, manual-value
    precedence, memoization) instead of hard-coding `context_window=`. Anything that
    would reach the network fails the test."""

    id: str = _STUB_PROVIDER_ID
    display_name: str = "Test stub"
    requires_key: bool = False
    preset: ProviderPreset = ProviderPreset()

    @override
    def build_model(self, spec: EndpointSpec) -> Model:
        raise AssertionError("unexpected call: build_model")

    @override
    async def discover(
        self, base_url: str, api_key: str | None, *, client: object = None
    ) -> list[str]:
        raise AssertionError("unexpected call: discover")

    @override
    async def probe(self, base_url: str, api_key: str | None, *, client: object = None) -> None:
        raise AssertionError("unexpected call: probe")

    @override
    async def context_window(
        self, base_url: str, api_key: str | None, model: str, *, client: object = None
    ) -> int | None:
        raise AssertionError("unexpected call: context_window")

    @override
    async def model_limits(
        self, base_url: str, api_key: str | None, model: str, *, client: object = None
    ) -> ModelLimits:
        return ModelLimits(context_window=STUB_CONTEXT_WINDOW)

    @override
    def reasoning_off(self, descriptor: ModelDescriptor) -> ModelSettings:
        return OPENAI_COMPAT.reasoning_off(descriptor)

    @override
    def model_settings(self, descriptor: ModelDescriptor) -> ModelSettings:
        return OPENAI_COMPAT.model_settings(descriptor)


async def stub_resolution(
    registry: ModelRegistry,
    model: Model,
    *,
    reasoning_off: ModelSettings | None = None,
    with_effort: Callable[[ThinkingEffort], Model] | None = None,
) -> ResolvedModel:
    """A ``ResolvedModel`` whose window was discovered through ``registry``'s own cache."""
    from services.registry import ResolvedModel

    spec = _stub_spec()
    [resolved] = await registry.with_model_limits([spec])
    return ResolvedModel(
        model=model,
        reasoning_off=reasoning_off or {},
        context_window=resolved.context_window,
        with_effort=with_effort,
    )


def _stub_spec() -> EndpointSpec:
    from services.endpoint_spec import EndpointSpec

    # `context_window=None` is the point: it is what sends `with_model_limits` to
    # the provider instead of short-circuiting on an operator-set value.
    return EndpointSpec(
        base_url="http://stub.invalid/v1",
        model="stub-model",
        provider=_STUB_PROVIDER_ID,
        context_window=None,
    )


def register_stub_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """Add the stub adapter to the provider registry for one test.

    Patched through ``monkeypatch`` so the id cannot leak into `all_providers()` in other tests."""
    from services import providers

    registry = dict(providers.registry())
    registry[_STUB_PROVIDER_ID] = _StubProvider()
    monkeypatch.setattr(providers, "_PROVIDERS", registry)


def sent_texts(request: ModelMessage) -> list[str]:
    """The text ``request`` carries on the user channel, stored or as a model received it:
    the operator's words, and each typed part's body, whether still a part or rendered
    (as ``TextContent``)."""
    from pydantic_ai import ModelRequest, UserPromptPart
    from pydantic_ai.messages import CapabilityPart, TextContent

    if not isinstance(request, ModelRequest):
        return []
    texts: list[str] = []
    for part in request.parts:
        if isinstance(part, CapabilityPart):
            content = part.model_content()
        elif isinstance(part, UserPromptPart):
            content = part.content
        else:
            continue
        items: Sequence[object] = (
            [content] if isinstance(content, str) else content if isinstance(content, list) else []
        )
        for item in items:
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, TextContent):
                texts.append(item.content)
    return texts


def is_fold_request(messages: Sequence[ModelMessage]) -> bool:
    """Whether a model request is a compaction summary — the turn's replay with the
    compaction instructions appended as the last request, in the platform's voice: a
    system part, or a ``<system>`` block where the model's profile has no other way."""
    from pydantic_ai import ModelRequest, SystemPromptPart

    from prompts.compaction import COMPACT_INSTRUCTIONS

    last = messages[-1] if messages else None
    if not isinstance(last, ModelRequest):
        return False
    opening = COMPACT_INSTRUCTIONS.split("\n", 1)[0]
    system = [p.content for p in last.parts if isinstance(p, SystemPromptPart)]
    return any(opening in text for text in [*system, *sent_texts(last)])


def briefing_of(summary: object) -> str:
    """What the model wrote of a fold's summary, without the operator messages the chassis
    adds after it."""
    from prompts.compaction import COMPACT_OPERATOR_SECTION

    assert isinstance(summary, str)
    return summary.split(f"## {COMPACT_OPERATOR_SECTION}")[0].strip()


def fold_aware_model(*, answer: str = "the answer", summary: str = "FOLDED AWAY") -> FunctionModel:
    """A main model that writes ``summary`` for a fold request and ``answer`` for anything else."""
    from pydantic_ai import ModelResponse, TextPart

    def _text(messages: Sequence[ModelMessage]) -> str:
        return summary if is_fold_request(messages) else answer

    async def respond(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(content=_text(messages))])

    async def stream(messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
        yield _text(messages)

    return FunctionModel(respond, stream_function=stream)


class FoldArgs(TypedDict):
    agent: TurnAgent
    deps: RunDeps


def fold_with(
    summary: str, *, categories: Mapping[str, AbstractToolset[RunDeps]] | None = None
) -> FoldArgs:
    """The ``agent``/``deps`` pair ``compact_conversation`` writes a summary with: a turn's
    agent on a model that answers the fold with ``summary``, and the deps a turn would run
    it with. ``categories`` defaults to none, so no tool is offered."""
    from agent.factory import build_agent
    from agent.turn import turn_deps
    from runs import Run, RunStream

    run = Run(id="fold", kind="chat", owner_id="operator", stream=RunStream())
    return {
        "agent": build_agent(
            fold_aware_model(summary=summary),
            categories={} if categories is None else categories,
        ),
        "deps": turn_deps(run, conversation_id="c"),
    }


def patch_model_resolution(
    monkeypatch: pytest.MonkeyPatch, *, output_text: str = "hi", call_tools: Sequence[str] = ()
) -> None:
    """Point registry resolution at a ``TestModel`` so route tests run without a live model.

    ``resolve_detailed`` is the single entry point, so the ``main`` and background models
    both come through it. ``call_tools=()`` keeps a plain text turn: the default catalog
    has an approval-gated tool that would park the run."""
    from services.registry import ModelRegistry

    register_stub_provider(monkeypatch)

    def _model() -> TestModel:
        return TestModel(custom_output_text=output_text, call_tools=list(call_tools))

    async def resolve_detailed(self: ModelRegistry, _role: str, **_kwargs: object) -> ResolvedModel:
        return await stub_resolution(self, _model())

    monkeypatch.setattr(ModelRegistry, "resolve_detailed", resolve_detailed)


async def granting_store(
    owner: str, conv: str, *tool_names: str, ttl_s: float = 3600
) -> ApprovalGrantStore:
    """An ``ApprovalGrantStore`` on a throwaway DB that pre-grants ``tool_names`` in ``conv``,
    so a gated tool runs inline instead of parking."""
    from core.db import init_db, make_engine
    from services.approval_grants import ApprovalGrantStore

    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    store = ApprovalGrantStore(engine, ttl_s)
    for name in tool_names:
        _ = await store.grant(owner, conv, name)
    return store


def composer_of(app: FastAPI) -> ThreadComposer:
    """A ``ThreadComposer`` over the booted app's own services."""
    from core.config import get_settings
    from routes.chat.thread_composer import ThreadComposer

    state = app_state(app)
    return ThreadComposer(
        agents=state.agents,
        model_registry=state.models,
        conversations=state.conversations,
        settings_store=state.settings_store,
        offline=state.offline,
        settings=get_settings(),
        capabilities=state.capabilities,
        categories=state.tool_categories,
        dormant=state.dormant_summaries,
        instruction_providers=state.instruction_providers,
        availability=state.category_availability,
    )


def swap_tool_catalog(app: FastAPI, categories: Mapping[str, AbstractToolset[RunDeps]]) -> None:
    """Replace the booted app's tool catalog **in place**: the chat route, the resume path
    and the scheduler share one dict, so rebinding `app.state.tool_categories` would miss them."""
    current = app_state(app).tool_categories
    current.clear()
    current.update(categories)


def full_tool_categories() -> dict[str, AbstractToolset[RunDeps]]:
    """The category mapping a real app assembles (core plus manifest `toolsets`), unbooted."""
    from devkit.prompts import full_tool_categories as assembled

    return assembled()


@asynccontextmanager
async def client_app(
    *,
    auth_enabled: bool = False,
    passphrase: str | None = "test-passphrase",
    home: Path | None = None,
) -> AsyncGenerator[tuple[httpx2.AsyncClient, FastAPI]]:
    """A booted app + async client, backed by a throwaway in-memory DB.

    By default auth is off and a passphrase unlocks the vault at boot; the auth tests pass
    ``auth_enabled=True, passphrase=None`` to exercise setup/login.

    ``home`` swaps the throwaway for a directory the caller owns, with a file database
    in it, so a second app booted on the same ``home`` is the first one restarted.
    """
    with tempfile.TemporaryDirectory() as tmp:
        root = home if home is not None else Path(tmp)
        settings = Settings(
            db_url="sqlite:///:memory:" if home is None else f"sqlite:///{root / 'app.db'}",
            data_dir=root,
            # Worktrees live outside `data_dir` (the host fence denies it), so they need their
            # own redirect or a test cuts real worktrees into the operator's home.
            worktrees_dir=root / "worktrees",
            auth_enabled=auth_enabled,
            unlock_passphrase=passphrase,
            # No VM side effects at boot; tests that need one inject a fake (app.state.sandbox).
            searxng_enabled=False,
            web_fetch_enabled=False,
            sandbox_enabled=False,
            # Assume online so the offline monitor's boot probe makes no real connection.
            offline_check_enabled=False,
        )
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
                yield client, app


async def collect_sse_events(
    client: httpx2.AsyncClient, run_id: str, *, last_event_id: int | None = None
) -> list[dict[str, JsonValue]]:
    """Drain a run's SSE stream to a list of decoded event envelopes."""
    params = {} if last_event_id is None else {"last_event_id": last_event_id}
    events: list[dict[str, JsonValue]] = []
    async with client.stream("GET", f"/runs/{run_id}/events", params=params) as resp:
        assert resp.status_code == 200
        async for line in resp.aiter_lines(max_line_length=None):
            if line.startswith("data:"):
                events.append(obj(parse_json(line[len("data:") :].strip())))
    return events


def group_running(pgid: int) -> bool:
    """Whether a process group has a member that is not a zombie. A container whose init
    does not reap orphans leaves a killed child as a zombie, which still answers signal 0."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # macOS answers EPERM, not ESRCH, for a group whose only members are zombies.
        return False
    proc = Path("/proc")
    if not proc.is_dir():
        return True
    for stat in proc.glob("[0-9]*/stat"):
        try:
            state, _ppid, group = stat.read_text().rsplit(")", 1)[1].split()[:3]
        except OSError, IndexError, ValueError:
            continue
        if int(group) == pgid and state != "Z":
            return True
    return False


def parked_turn(run: Run) -> ParkedTurn:
    payload = run.parked_payload
    assert isinstance(payload, ParkedTurn)
    return payload


async def await_parked(app: FastAPI, run_id: str) -> Run:
    """The run once it reaches ``awaiting_input``.

    Polls with a real sleep, not a bare yield: under full-suite load the background run
    needs wall-clock time to park, and 100 ``sleep(0)`` yields can starve before it does.
    """
    runs = app_state(app).runs
    for _ in range(200):
        run = runs.get(run_id)
        if run is not None and run.status == "awaiting_input":
            return run
        await asyncio.sleep(0.01)
    raise AssertionError("run never parked")


async def settle(app: FastAPI) -> None:
    """Wait until nothing is running: every live run, the terminal hooks they fire, and
    the turns the inbox starts after them. A parked run counts as settled."""
    state = app_state(app)
    for _ in range(100):
        live = [r for r in state.runs.list() if not r.is_terminal and not r.is_parked]
        hooks = list(state.run_terminal_tasks)
        dispatcher = state.inbox_dispatcher
        kicks = isinstance(dispatcher, InboxDispatcher) and dispatcher.pending
        if not live and not hooks and not kicks:
            return
        for run in live:
            await run.wait()
        _ = await asyncio.gather(*hooks, return_exceptions=True)
        if isinstance(dispatcher, InboxDispatcher):
            await dispatcher.drain()
        await asyncio.sleep(0.01)
    raise AssertionError("runs never settled")


def run_bodies(run: Run) -> list[EventBody]:
    return [e.body for e in run.stream.replay()]


def bodies_of[T](run: Run, kind: type[T]) -> list[T]:
    return [b for b in run_bodies(run) if isinstance(b, kind)]


def first_body[T](run: Run, kind: type[T]) -> T:
    return next(b for b in run_bodies(run) if isinstance(b, kind))


async def watch_stream(stream: RunStream, *, watching: bool = True) -> asyncio.Task[None]:
    """A subscriber draining ``stream`` in the background, registered by the time this returns."""

    async def consume() -> None:
        async for _ in stream.subscribe(watching=watching):
            pass

    task = asyncio.create_task(consume())
    await asyncio.sleep(0)
    return task


async def leave_stream(task: asyncio.Task[None]) -> None:
    """Detach a :func:`watch_stream` subscriber, as a client disconnect does."""
    _ = task.cancel()
    with suppress(asyncio.CancelledError):
        await task
