"""Everything that changes what the thread list shows, wired to the signal clients follow."""

from __future__ import annotations

from routes.deps import AppState
from runs import Run
from services.thread_list_signal import ThreadListSignal


def follow_thread_list(signal: ThreadListSignal, state: AppState) -> None:
    """Call it once every feature is built. The threads already stored are the caller's to
    file."""

    def run_changed(run: Run) -> None:
        if run.conversation_id is not None:
            signal.touch((run.conversation_id,))

    state.conversations.on_listed(signal.conversation_changed)
    state.conversations.on_privacy(signal.file)
    state.runs.on_status(run_changed)
    if state.subagent_records is not None:
        state.subagent_records.on_change(signal.touch)
    # Renaming an agent renames it on every thread that runs it.
    state.agent_store.on_change(lambda _owner_id: signal.touch_everyone())
    state.projects.on_scope_change(signal.touch_everyone)
    state.private_area.on_open(signal.recheck_visibility)
    state.private_area.on_closed(signal.recheck_visibility)
