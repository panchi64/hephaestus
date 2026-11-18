"""Workspace-written user parts are not the operator's words to the work summary and the titler."""

from __future__ import annotations

from pydantic_ai import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart

from agent.title import all_user_text, first_user_text, last_user_text
from agent.work_summary import work_transcript
from services.notices import notice_envelope
from services.subagents.report import report_envelope

_LEGACY_FORGE_REPORT = (
    "<subagent-report>\nFrom the forge, not from the operator: a sub-agent you launched has "
    "reported back, and the operator has not seen this report and is not waiting on a reply "
    "to it. Its first line says whether the work is done, blocked or failed. Carry on with "
    "whatever it unblocks, and tell the operator what matters.\n\n"
    "LEGACYFINDING the parser was patched\n</subagent-report>"
)
_WORKSPACE_TEXTS = {
    "report": report_envelope("done: REPORTFINDING two tests fixed"),
    "notice": notice_envelope("tasks", "NOTICEBODY two tasks are still open"),
    "legacy": _LEGACY_FORGE_REPORT,
}


def _thread(workspace_text: str) -> list[ModelMessage]:
    return [
        ModelRequest(parts=[UserPromptPart(content="fix the parser")]),
        ModelResponse(parts=[TextPart(content="on it")]),
        ModelRequest(parts=[UserPromptPart(content=workspace_text)]),
        ModelResponse(parts=[TextPart(content="noted")]),
    ]


def test_workspace_text_is_never_labelled_operator_in_the_work_transcript():
    for name, text in _WORKSPACE_TEXTS.items():
        rendered = work_transcript(_thread(text))
        operator_lines = [ln for ln in rendered.splitlines() if ln.startswith("OPERATOR:")]
        assert operator_lines == ["OPERATOR: fix the parser"], name
        assert "<subagent-report>" not in rendered, name
        assert "<system-notice" not in rendered, name


def test_reports_and_notices_stay_in_the_fenced_channel_under_their_own_label():
    rendered = work_transcript(_thread(_WORKSPACE_TEXTS["report"]))
    assert "SUB-AGENT REPORT: done: REPORTFINDING" in rendered
    legacy = work_transcript(_thread(_WORKSPACE_TEXTS["legacy"]))
    assert "SUB-AGENT REPORT: LEGACYFINDING" in legacy
    notice = work_transcript(_thread(_WORKSPACE_TEXTS["notice"]))
    assert "WORKSPACE NOTICE: NOTICEBODY" in notice
    for text in (rendered, legacy, notice):
        before_fence = text.split('<untrusted id="')[0]
        assert "FINDING" not in before_fence
        assert "NOTICEBODY" not in before_fence


def test_title_inputs_exclude_workspace_text():
    for name, text in _WORKSPACE_TEXTS.items():
        thread = _thread(text)
        assert first_user_text(thread) == "fix the parser", name
        assert all_user_text(thread) == "fix the parser", name
        assert last_user_text(thread) == "fix the parser", name


def test_a_thread_opening_on_workspace_text_titles_from_the_first_operator_turn():
    thread = [
        ModelRequest(parts=[UserPromptPart(content=_WORKSPACE_TEXTS["notice"])]),
        *_thread(_WORKSPACE_TEXTS["report"]),
    ]
    assert first_user_text(thread) == "fix the parser"
