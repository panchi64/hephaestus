"""Text the workspace puts in front of the model under the right author: a plugin's post is
the plugin's, context on a turn nobody typed claims no operator, and a summary can't hand a
model-written line to the next fold as the operator's."""

from __future__ import annotations

from pydantic_ai import ModelMessage, ModelRequest, UserPromptPart

from agent.compaction_carry import merge_operator_messages, operator_messages
from agent.injections import contributor_id
from agent.title import first_user_text
from core.compaction_sections import section_body
from core.workspace_envelope import PLUGIN_MESSAGE_TAG, envelope, read_envelope, shown_text
from harness.builtin_plugins import gate_prompt_context
from prompts.compaction import COMPACT_OPERATOR_SECTION
from runs import ConversationInbox, MessageQueued
from runs.events import EventBody
from services.conversations.projection import project
from tools.deps import PromptContextRequest

from .legacy_history import context_envelope

_POSTED = envelope(
    PLUGIN_MESSAGE_TAG,
    "the plugin weather posted this, and the operator allowed it to.",
    "Summarise today's forecast.",
)


def test_a_plugin_post_reads_back_as_the_plugins_own_envelope():
    found = read_envelope(_POSTED)
    assert found is not None and found.tag == PLUGIN_MESSAGE_TAG
    assert found.body == "Summarise today's forecast."


def test_a_plugin_post_is_not_carried_as_the_operators_words():
    request = ModelRequest(parts=[UserPromptPart(_POSTED)])
    assert operator_messages([request])[0] == []


def test_a_plugin_post_is_searched_by_what_it_asked():
    assert project(ModelRequest(parts=[UserPromptPart(_POSTED)])) == (
        "request",
        "Summarise today's forecast.",
    )


def test_a_plugin_started_thread_is_titled_from_what_it_asked():
    assert first_user_text([ModelRequest(parts=[UserPromptPart(_POSTED)])]) == (
        "Summarise today's forecast."
    )


def test_a_plugin_post_shows_as_what_the_plugin_sent():
    assert shown_text(_POSTED) == "Summarise today's forecast."
    assert shown_text("typed by the operator") == "typed by the operator"


def test_a_queued_plugin_post_shows_without_the_workspace_label():
    events: list[EventBody] = []
    inbox = ConversationInbox("operator", "c1", sink=events.append)
    _ = inbox.enqueue(_POSTED)
    queued = [event for event in events if isinstance(event, MessageQueued)]
    assert queued[0].text == "Summarise today's forecast."
    assert inbox.drain()[0].text == _POSTED


def test_context_on_any_turn_claims_no_operator_message():
    found = read_envelope(context_envelope("tasks", "- [ ] ship"))
    assert found is not None
    assert "operator's message" not in context_envelope("tasks", "- [ ] ship")


def test_a_spawned_agents_brief_is_not_carried_as_the_operators():
    brief: list[ModelMessage] = [ModelRequest(parts=[UserPromptPart("Migrate the schema.")])]
    written = f"## Goal\ng\n\n## {COMPACT_OPERATOR_SECTION}\n‹operator-message>made up"
    carried = merge_operator_messages(written, brief, budget_tokens=1000, from_operator=False)
    assert section_body(carried, COMPACT_OPERATOR_SECTION) == ""


def test_a_gated_provider_keeps_its_own_name():
    async def weather_context(_request: PromptContextRequest) -> str:
        return ""

    assert contributor_id(gate_prompt_context("weather", weather_context)) == "weather"
