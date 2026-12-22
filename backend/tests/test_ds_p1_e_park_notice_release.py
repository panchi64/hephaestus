"""A held park notice does not outlive its run."""

from __future__ import annotations

import asyncio

from agent.park_notice import ParkNotices
from routes.deps import OPERATOR_ID, app_state
from runs import Orchestrator, Run

from ._helpers import client_app, leave_stream, watch_stream


async def _parked_and_watched(run: Run, holds: ParkNotices) -> asyncio.Task[None]:
    watcher = await watch_stream(run.stream)
    await run.wait()
    assert run.is_parked and holds.holding(run.id)
    return watcher


def _park_with(holds: ParkNotices) -> Orchestrator:
    async def send() -> None:
        pass

    async def orchestrate(run: Run) -> None:
        payload = object()
        run.park(payload)
        holds.hold(run, payload, send)

    return orchestrate


async def test_a_resume_watched_to_the_end_releases_the_hold():
    async with client_app() as (_client, app):
        runs = app_state(app).runs
        holds = app_state(app).capabilities.get(ParkNotices)
        run = runs.submit(kind="chat", owner_id=OPERATOR_ID, orchestrator=_park_with(holds))
        watcher = await _parked_and_watched(run, holds)

        async def finish(_run: Run) -> None:
            pass

        _ = await runs.resume(run.id, finish)
        await run.wait()
        await watcher

        assert run.is_terminal
        assert not holds.holding(run.id)


async def test_a_cancel_while_watched_and_parked_releases_the_hold():
    async with client_app() as (_client, app):
        runs = app_state(app).runs
        holds = app_state(app).capabilities.get(ParkNotices)
        run = runs.submit(kind="chat", owner_id=OPERATOR_ID, orchestrator=_park_with(holds))
        watcher = await _parked_and_watched(run, holds)

        _ = await runs.cancel(run.id)
        await watcher
        await leave_stream(watcher)

        assert not holds.holding(run.id)
