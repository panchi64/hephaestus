"""What the runs of threads deleted by older versions still say, erased once
(``services/leftovers.py``)."""

from __future__ import annotations

from sqlmodel import Session, col, select

from models.conversation import Conversation

from ..models import ScheduledTask, TaskRun

#: The setting that records the cleanup was done.
DONE_KEY = "routines.deleted_threads_cleaned"


def erase_run_summaries(session: Session, owner_id: str) -> int:
    """The runs stay, with their status and times. A run that names no thread is left alone:
    nothing says whether it ever had one."""
    runs = session.exec(
        select(TaskRun)
        .join(ScheduledTask, col(TaskRun.task_id) == col(ScheduledTask.id))
        .where(ScheduledTask.owner_id == owner_id)
        .where(col(TaskRun.summary_enc).is_not(None))
        .where(col(TaskRun.conversation_id).is_not(None))
        .where(col(TaskRun.conversation_id).not_in(select(Conversation.id)))
    ).all()
    for run in runs:
        run.summary_enc = None
        session.add(run)
    return len(runs)
