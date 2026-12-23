"""Listeners: all of them hear of a change, whatever one of them does with it."""

from __future__ import annotations

import logging

import pytest

from core.callbacks import AsyncCallbacks, Callbacks


def test_every_listener_is_called_in_order_with_what_was_fired():
    heard: list[tuple[str, str, int]] = []
    listeners: Callbacks[str, int] = Callbacks("store")
    listeners.add(lambda owner, count: heard.append(("first", owner, count)))
    listeners.add(lambda owner, count: heard.append(("second", owner, count)))

    listeners.fire("operator", 3)

    assert heard == [("first", "operator", 3), ("second", "operator", 3)]
    assert len(listeners) == 2


def test_a_listener_that_raises_is_logged_and_the_rest_still_hear(
    caplog: pytest.LogCaptureFixture,
):
    heard: list[str] = []
    listeners: Callbacks[str] = Callbacks("skills")

    def fail(_owner: str) -> None:
        raise RuntimeError("boom")

    listeners.add(fail)
    listeners.add(heard.append)

    with caplog.at_level(logging.ERROR, logger="core.callbacks"):
        listeners.fire("operator")

    assert heard == ["operator"]
    assert any("skills: a listener failed" in r.getMessage() for r in caplog.records)


def test_a_listener_added_while_firing_waits_for_the_next_time():
    heard: list[str] = []
    listeners: Callbacks[()] = Callbacks("test")
    listeners.add(lambda: listeners.add(lambda: heard.append("late")))

    listeners.fire()
    assert heard == []

    listeners.fire()
    assert heard == ["late"]


def test_firing_once_forgets_each_listener_and_keeps_one_added_meanwhile():
    listeners: Callbacks[()] = Callbacks("test")
    heard: list[str] = []

    def again() -> None:
        heard.append("once")
        listeners.add(lambda: heard.append("next time"))

    listeners.add(again)

    listeners.fire_once()
    assert heard == ["once"]
    assert len(listeners) == 1

    listeners.fire_once()
    assert heard == ["once", "next time"]
    assert len(listeners) == 0


def test_an_owner_can_have_the_first_failure_raised_after_all_have_heard(
    caplog: pytest.LogCaptureFixture,
):
    heard: list[str] = []
    listeners: Callbacks[str] = Callbacks(
        "privacy", describe=lambda thread: f"thread {thread}", reraise=True
    )

    def fail(_thread: str) -> None:
        raise RuntimeError("boom")

    listeners.add(fail)
    listeners.add(heard.append)

    with caplog.at_level(logging.ERROR, logger="core.callbacks"):
        with pytest.raises(RuntimeError, match="boom"):
            listeners.fire("t1")

    assert heard == ["t1"]
    assert any("privacy: a listener failed for thread t1" in r.getMessage() for r in caplog.records)


def test_the_listeners_can_be_walked_by_an_owner_that_calls_them_itself():
    listeners: Callbacks[int] = Callbacks("hooks", level=logging.WARNING)
    seen: list[int] = []
    listeners.add(seen.append)
    listeners.add(lambda n: seen.append(n * 2))

    for listener in listeners:
        listener(2)

    assert seen == [2, 4]


async def test_awaited_listeners_run_one_after_another_past_a_failure(
    caplog: pytest.LogCaptureFixture,
):
    heard: list[str] = []
    listeners: AsyncCallbacks[str] = AsyncCallbacks("private area")

    async def first(thread: str) -> None:
        heard.append(f"first {thread}")

    async def fail(_thread: str) -> None:
        raise RuntimeError("boom")

    async def last(thread: str) -> None:
        heard.append(f"last {thread}")

    for listener in (first, fail, last):
        listeners.add(listener)

    with caplog.at_level(logging.ERROR, logger="core.callbacks"):
        await listeners.fire("t1")

    assert heard == ["first t1", "last t1"]
    assert any("private area: a listener failed" in r.getMessage() for r in caplog.records)
