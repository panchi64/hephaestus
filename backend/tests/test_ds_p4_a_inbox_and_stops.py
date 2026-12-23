"""The inbox's short answers, what a queued message carries, and the one record of who
stopped a thread."""

from __future__ import annotations

import random
import time
from typing import cast

import pytest

from harness.manifests._subagent_wake import SubagentWake
from harness.manifests._tree_budget import TreeBudgets
from routes.deps import OPERATOR_ID, app_state
from runs import TurnPayload
from runs.events import MessageSource
from runs.inbox import ConversationInbox
from runs.stop import StopCause
from services.agents import builtin_roster
from services.subagents import SubagentParent, SubtreeStopper
from tests._helpers import client_app, patch_model_resolution, settle
from tests.test_subagents_launch import launcher_of, records_of

_SOURCES: tuple[MessageSource, ...] = ("operator", "subagent", "agent", "system")


def test_the_lead_and_has_deliverable_agree_with_the_sorted_inbox():
    rng = random.Random(4)
    for _ in range(300):
        inbox = ConversationInbox("owner")
        for n in range(rng.randrange(6)):
            message = inbox.enqueue(
                str(n),
                source=rng.choice(_SOURCES),
                payload=TurnPayload() if rng.random() < 0.2 else None,
                ahead=rng.random() < 0.3,
            )
            if rng.random() < 0.3:
                _ = inbox.hold(message.id, True)
        deliverable = inbox.deliverable()
        assert inbox.has_deliverable() is bool(deliverable)
        first = deliverable[0] if deliverable else None
        assert inbox.lead() == (inbox.next_turn_item() or first)


def test_an_edited_or_held_message_keeps_the_prompt_it_was_sent_under():
    inbox = ConversationInbox("owner")
    message = inbox.enqueue(
        "go on", source="agent", ledger_prompt_message_id="T1", ledger_thread="root"
    )
    assert inbox.edit(message.id, "go on then") and inbox.hold(message.id, True)
    kept = inbox.get(message.id)
    assert kept is not None
    assert (kept.ledger_prompt_message_id, kept.ledger_thread) == ("T1", "root")


def test_a_tree_with_threads_waiting_outlasts_any_number_of_idle_ones():
    budgets = TreeBudgets(limit=2)
    assert budgets.spend("idle") and budgets.spend("held")
    assert budgets.wait("held", "owner", "thread")
    for n in range(500):
        assert budgets.spend(f"other-{n}")

    assert budgets.spent("idle") == 0
    assert budgets.spent("held") == 1
    assert budgets.release("held") == {("owner", "thread")}
    assert not budgets.is_waiting("thread")


def test_a_refund_for_a_turn_spent_before_the_operator_wrote_leaves_the_new_budget_alone():
    budgets = TreeBudgets(limit=5)
    assert budgets.spend("tree")
    before = budgets.resets("tree")
    budgets.reset("tree")
    assert budgets.spend("tree") and budgets.spend("tree")

    budgets.refund("tree", before)
    assert budgets.spent("tree") == 2

    budgets.refund("tree", budgets.resets("tree"))
    assert budgets.spent("tree") == 1


async def test_a_settling_run_does_not_make_an_earlier_stop_look_recent(
    monkeypatch: pytest.MonkeyPatch,
):
    patch_model_resolution(monkeypatch)
    async with client_app() as (_client, app):
        started = await launcher_of(app).launch(
            OPERATOR_ID,
            builtin_roster()["explorer"],
            "look into it",
            handle="reader",
            parent=SubagentParent(conversation_id="parent-1"),
        )
        await settle(app)
        thread = started.conversation_id
        wake = cast(object, app.state.subagent_wake)
        assert isinstance(wake, SubagentWake)
        row = await records_of(app).by_child(thread)
        assert row is not None

        # A stop this process only learns of when it settles names its cause, not a time.
        await wake.stopped_idle(row, StopCause.operator)
        assert wake.stop_cause(thread) is StopCause.operator
        assert wake.stopped_since(thread, 0.0) is None

        began = time.monotonic()
        _ = await app_state(app).capabilities.get(SubtreeStopper).stop_below(OPERATOR_ID, thread)
        assert wake.stopped_since(thread, began) is StopCause.operator

        later = time.monotonic()
        await wake.stopped_idle(row, StopCause.parent)
        assert wake.stop_cause(thread) is StopCause.parent
        assert wake.stopped_since(thread, began) is StopCause.operator
        assert wake.stopped_since(thread, later) is None

        # Stopping what is below a thread leaves who stopped the thread's own agent.
        _ = await app_state(app).capabilities.get(SubtreeStopper).stop_below(OPERATOR_ID, thread)
        assert wake.stop_cause(thread) is StopCause.parent
        assert wake.stopped_since(thread, later) is StopCause.operator
        await settle(app)
