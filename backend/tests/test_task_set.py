"""Background tasks one owner keeps: held until done, heard when they fail, stopped in time."""

from __future__ import annotations

import asyncio
import logging

import pytest

from core.tasks import TaskSet


async def test_a_task_is_kept_until_it_is_done():
    tasks = TaskSet("test")
    release = asyncio.Event()

    task = tasks.spawn(release.wait())
    await asyncio.sleep(0)
    assert len(tasks) == 1 and list(tasks) == [task]

    release.set()
    _ = await tasks.wait()
    await asyncio.sleep(0)
    assert len(tasks) == 0


async def test_a_task_that_fails_is_logged_under_its_owners_name(
    caplog: pytest.LogCaptureFixture,
):
    tasks = TaskSet("reindex")

    async def fail() -> None:
        raise RuntimeError("boom")

    with caplog.at_level(logging.ERROR, logger="core.tasks"):
        _ = tasks.spawn(fail())
        _ = await tasks.wait()
        await asyncio.sleep(0)

    failures = [r for r in caplog.records if "reindex: a background task failed" in r.getMessage()]
    assert len(failures) == 1
    assert failures[0].exc_info is not None and isinstance(failures[0].exc_info[1], RuntimeError)


async def test_an_owner_whose_callers_await_the_task_can_keep_failures_quiet(
    caplog: pytest.LogCaptureFixture,
):
    tasks = TaskSet("calendar", log_failures=False)

    async def fail() -> None:
        raise RuntimeError("boom")

    with caplog.at_level(logging.ERROR, logger="core.tasks"):
        task = tasks.spawn(fail())
        with pytest.raises(RuntimeError):
            await task
        await asyncio.sleep(0)

    assert caplog.records == []


async def test_a_cancelled_task_is_not_a_failure(caplog: pytest.LogCaptureFixture):
    tasks = TaskSet("test")
    with caplog.at_level(logging.ERROR, logger="core.tasks"):
        _ = tasks.spawn(asyncio.Event().wait())
        await asyncio.sleep(0)
        tasks.cancel()
        _ = await tasks.wait()
        await asyncio.sleep(0)

    assert caplog.records == []
    assert len(tasks) == 0


async def test_stopping_waits_for_a_quick_task_and_cancels_a_stuck_one(
    caplog: pytest.LogCaptureFixture,
):
    tasks = TaskSet("deliveries")
    done: list[str] = []

    async def quick() -> None:
        await asyncio.sleep(0.01)
        done.append("quick")

    stuck = tasks.spawn(asyncio.Event().wait())
    _ = tasks.spawn(quick())

    with caplog.at_level(logging.WARNING, logger="core.tasks"):
        await tasks.stop(timeout=0.2)

    assert done == ["quick"]
    assert stuck.cancelled()
    assert any("deliveries: cancelling 1 task(s)" in r.getMessage() for r in caplog.records)


async def test_stopping_reaches_a_task_started_while_it_waited():
    tasks = TaskSet("hooks")
    children: list[asyncio.Task[bool]] = []

    async def parent() -> None:
        await asyncio.sleep(0.01)
        children.append(tasks.spawn(asyncio.Event().wait()))
        _ = await asyncio.Event().wait()

    _ = tasks.spawn(parent())

    await tasks.stop(timeout=0.1)
    await asyncio.sleep(0)

    assert len(children) == 1 and children[0].cancelled()
    assert len(tasks) == 0


async def test_a_bounded_wait_says_whether_everything_finished():
    tasks = TaskSet("test")
    release = asyncio.Event()
    _ = tasks.spawn(release.wait())

    assert not await tasks.wait(0.01)

    release.set()
    assert await tasks.wait(1)


async def test_a_task_started_elsewhere_can_be_kept_too():
    tasks = TaskSet("test")
    task = asyncio.create_task(asyncio.sleep(0))

    tasks.adopt(task)
    assert len(tasks) == 1

    _ = await tasks.wait()
    await asyncio.sleep(0)
    assert len(tasks) == 0
