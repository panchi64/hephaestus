"""How a file's threads may join the ones already here.

Anyone at the app can make a backup file under a passphrase of their own, so the ids in one
prove nothing. Only this host's own rows say that a thread here belongs with another: a file
never ties one to a thread it names, and never moves one across the Private area.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from sqlmodel import Session, select

from models._fields import new_id
from models.conversation import Conversation, Message
from models.subagent import SubagentRecord
from models.upload import select_private_ids
from services.shapes import as_list
from services.subagent_store import REPORTED_STATUSES

type FileRow = dict[str, object]

_FINISHED = REPORTED_STATUSES - {"blocked"}


@dataclass(frozen=True)
class LocalThreads:
    """What this host's own rows say about how its threads belong together."""

    parents: Mapping[str, str | None]
    private: frozenset[str]
    #: Who launched each thread, from the sub-agent register, where the launcher is still here.
    #: It outlives the thread it names, so it vouches for one deleted here.
    launchers: Mapping[str, str]
    #: Threads whose parent is gone, by that parent's id.
    waiting: Mapping[str, tuple[str, ...]]
    private_uploads: frozenset[str]

    @classmethod
    def read(cls, session: Session, owner_id: str) -> LocalThreads:
        rows = session.exec(
            select(Conversation.id, Conversation.parent_id, Conversation.private)
        ).all()
        parents = {thread: parent for thread, parent, _ in rows}
        waiting: dict[str, tuple[str, ...]] = defaultdict(tuple)
        for thread, parent in parents.items():
            if parent is not None and parent not in parents:
                waiting[parent] += (thread,)
        launched = session.exec(
            select(SubagentRecord.child_conversation_id, SubagentRecord.parent_conversation_id)
        ).all()
        return cls(
            parents=parents,
            private=frozenset(thread for thread, _, private in rows if private),
            launchers={child: parent for child, parent in launched if parent in parents},
            waiting=dict(waiting),
            private_uploads=frozenset(session.exec(select_private_ids(owner_id)).all()),
        )

    def fit(self, family: list[FileRow], parts: Mapping[str, list[FileRow]]) -> bool:
        """Hold a family about to be written, its head first, to what this host knows.

        Rewrites the rows in place. A sub-agent's record outlives its thread, so one that names
        a thread outside the family keeps its report and gets a thread id that nothing has.

        Returns:
            Whether an ordinary thread had to let go of a file that is private here.

        Raises:
            ValueError: the family would tie a thread here to another, or can't be reached.
        """
        threads = {str(row["id"]): row for row in family}
        anchor = self._anchor(family[0], threads)
        for thread, row in threads.items():
            parent = row.get("parent_id")
            if thread != family[0]["id"] and parent not in threads:
                raise ValueError("a thread is outside the family it came with")
            if self.launchers.get(thread, parent) != parent:
                raise ValueError("a thread was launched by another one here")

        private = (
            anchor in self.private
            if anchor is not None
            else any(bool(row.get("private")) for row in family)
        )
        for thread in threads:
            if any((child in self.private) != private for child in self.waiting.get(thread, ())):
                raise ValueError("a thread here would change sides")
        for row in family:
            row["private"] = private

        messages = parts.get(Message.__name__, [])
        released = self._fit_messages(threads, messages, private=private)
        records = parts.get(SubagentRecord.__name__)
        if records is not None:
            root = str(family[0]["id"]) if anchor is None else self._root(anchor)
            prompts = {message["id"] for message in messages}
            for record in records:
                if not self._launched(record, threads):
                    record["child_conversation_id"] = new_id()
                _settle_record(record, root, prompts)
        return released

    def _anchor(self, head: FileRow, family: Mapping[str, FileRow]) -> str | None:
        """The thread here that the family hangs under, or None for one that stands alone."""
        parent = head.get("parent_id")
        if isinstance(parent, str) and parent in self.parents:
            if self.launchers.get(str(head["id"])) != parent:
                raise ValueError("nothing here says the thread belongs under that one")
            return parent
        if parent in family:
            raise ValueError("a thread is under itself")
        if head.get("ephemeral"):
            raise ValueError("a hidden thread with nothing above it can't be reached")
        head["parent_id"] = None
        return None

    def _root(self, thread: str) -> str:
        seen: set[str] = set()
        while thread not in seen:
            seen.add(thread)
            parent = self.parents.get(thread)
            if parent is None or parent not in self.parents:
                break
            thread = parent
        return thread

    def _launched(self, record: FileRow, family: Mapping[str, FileRow]) -> bool:
        """Whether the thread a record names really is under the one that carries it."""
        child, parent = str(record.get("child_conversation_id")), record["parent_conversation_id"]
        if child in family:
            return family[child].get("parent_id") == parent
        return child in self.parents and self.parents[child] == parent

    def _fit_messages(
        self, threads: Mapping[str, FileRow], messages: list[FileRow], *, private: bool
    ) -> bool:
        """Keep every message reference inside its own thread. An ordinary thread doesn't
        attach a file that is private here: the next recount would make the file ordinary."""
        own: dict[object, set[object]] = defaultdict(set)
        for message in messages:
            own[message["conversation_id"]].add(message["id"])
        for thread, row in threads.items():
            if row.get("active_leaf_id") not in own[thread]:
                row["active_leaf_id"] = None
        released = False
        for message in messages:
            siblings = own[message["conversation_id"]]
            parent = message.get("parent_id")
            if parent is not None and parent not in siblings:
                raise ValueError("a message follows one that isn't in its thread")
            if message.get("compacted_through") not in siblings:
                message["compacted_through"] = None
            attached = as_list(message.get("attachment_ids", []))
            if attached is None or not all(isinstance(item, str) for item in attached):
                raise TypeError("attachments are a list of ids")
            kept = [item for item in attached if private or item not in self.private_uploads]
            released = released or len(kept) < len(attached)
            message["attachment_ids"] = kept
        return released


def _settle_record(record: FileRow, root: str, prompts: set[object]) -> None:
    """A sub-agent's record as it stands once its run is gone. The run id is a new one, since
    deleting a thread cancels the runs its records name."""
    record["root_conversation_id"] = root
    record["run_id"] = new_id()
    if record.get("ledger_prompt_message_id") not in prompts:
        record["ledger_prompt_message_id"] = None
    # Only a record whose run was under way has either: a report still on its way to the
    # parent, or the status it had finished with before a message woke it.
    reported = record.get("filed_status") or record.get("standing_status")
    if reported in _FINISHED:
        record["status"] = reported
    record["filed_status"] = record["standing_status"] = None
