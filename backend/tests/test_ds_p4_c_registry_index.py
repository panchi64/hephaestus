"""RunRegistry's per-thread index answers exactly as a scan of the retained runs would."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Iterable
from datetime import timedelta

import pytest

from runs import Run, RunRegistry, RunStatus
from runs.events import now_utc
from runs.stream import RunStream

_OWNERS = ("ann", "bob")
_THREADS = ("t1", "t2", "t3")
# Few values, so runs on a thread often tie.
_STAMPS = tuple(now_utc() + timedelta(seconds=n) for n in range(3))


class _Probe(RunRegistry):
    def index(self) -> dict[tuple[str, str], list[str]]:
        return {key: list(held) for key, held in self._threads.items()}


async def _noop(_run: Run) -> None:
    return None


def _scan(reg: RunRegistry, conversation_id: str, owner_id: str) -> list[Run]:
    return [r for r in reg.list(owner_id) if r.conversation_id == conversation_id]


async def _settled_tasks(
    reg: RunRegistry, conversation_id: str, owner_id: str
) -> set[asyncio.Task[None]]:
    waited: set[asyncio.Task[None]] = set()

    async def record(tasks: Iterable[asyncio.Task[None]], *, timeout: float | None = None) -> None:
        assert timeout == 0
        waited.update(tasks)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(asyncio, "wait", record)
        await reg.settle_afterwork(conversation_id, owner_id, 0)
    return waited


async def _check(reg: _Probe) -> None:
    for owner in _OWNERS:
        for thread in _THREADS:
            held = _scan(reg, thread, owner)
            live = [r for r in held if not r.is_terminal]
            assert reg.active_run_for(thread, owner) is max(
                live, key=lambda r: r.created_at, default=None
            )
            assert reg.latest_run_for(thread, owner) is max(
                held, key=lambda r: r.created_at, default=None
            )
            assert await _settled_tasks(reg, thread, owner) == {
                task for r in held for task in r.afterwork
            }
    expected: dict[tuple[str, str], list[str]] = {}
    for run in reg.list():
        if run.conversation_id is not None:
            expected.setdefault((run.owner_id, run.conversation_id), []).append(run.id)
    assert reg.index() == expected


def _register(reg: RunRegistry, rng: random.Random, run_id: str) -> None:
    run = Run(
        id=run_id,
        kind="chat",
        owner_id=rng.choice(_OWNERS),
        conversation_id=rng.choice((*_THREADS, None)),
        stream=RunStream(),
    )
    run.created_at = rng.choice(_STAMPS)
    run.status = rng.choice((RunStatus.queued, RunStatus.running, RunStatus.awaiting_input))
    reg.register(run)


@pytest.mark.parametrize("seed", range(40))
async def test_index_matches_a_scan_after_every_step(seed: int):
    rng = random.Random(seed)
    reg = _Probe(max_retained=rng.randrange(4))
    release = asyncio.Event()
    afterwork: list[asyncio.Task[None]] = []

    async def linger() -> None:
        _ = await release.wait()

    for step in range(80):
        match rng.choice(("register", "register", "finish", "evict", "outlive", "replace")):
            case "register":
                _register(reg, rng, f"r{step}")
            case "replace" if reg.list():
                _register(reg, rng, rng.choice(reg.list()).id)
            case "finish" if reg.list():
                run = rng.choice(reg.list())
                run.status = rng.choice(
                    (RunStatus.done, RunStatus.blocked, RunStatus.cancelled, RunStatus.error)
                )
                run.ended_at = rng.choice(_STAMPS)
            case "evict":
                # `submit` is what evicts.
                await reg.submit(kind="chat", owner_id="ann", orchestrator=_noop).wait()
            case "outlive" if reg.list():
                task = asyncio.create_task(linger())
                afterwork.append(task)
                rng.choice(reg.list()).outlive(task)
            case _:
                pass
        await _check(reg)

    release.set()
    _ = await asyncio.gather(*afterwork)
    for run in reg.list():
        run.status = RunStatus.done
    # Let the finished afterwork drop out, so nothing holds a run past the cap.
    await asyncio.sleep(0)
    await reg.submit(kind="chat", owner_id="ann", orchestrator=_noop).wait()
    await _check(reg)


async def test_evicting_a_threads_last_run_drops_its_index_entry():
    reg = _Probe(max_retained=0)
    run = reg.submit(kind="chat", owner_id="ann", orchestrator=_noop, conversation_id="t1")
    await run.wait()

    await reg.submit(kind="chat", owner_id="ann", orchestrator=_noop).wait()

    assert reg.latest_run_for("t1", "ann") is None
    assert not reg.index()
