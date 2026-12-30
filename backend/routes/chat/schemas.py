"""Wire shapes of the chat surface: send, regenerate and edit bodies, and the created-run
reply. Chat preferences are ``services/chat_preferences.py``."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel
from pydantic_ai.settings import ThinkingEffort

from services.commands import Invocation
from services.permissions import PermissionLevel


class CommandInvocation(BaseModel):
    """Which slash command was picked, and what the operator typed after it."""

    #: A bare name (``reviewer``) or qualified (``agent:reviewer``), resolved against the
    #: narrowed catalog the picker was served, so an unoffered command can't be typed in.
    name: str
    argument: str = ""

    def recorded(self) -> Invocation:
        """The wire shape as the fact written onto the turn.

        Kept apart from :class:`~services.commands.Invocation` (what the store stamps and a
        regenerate reads back): merging them would put a route's Pydantic model into the
        conversation store's signature and the sealed blob's metadata, against the
        dependency direction.
        """
        return Invocation(name=self.name, argument=self.argument)


class NewFolder(BaseModel):
    path: str
    writable: bool = True


class ChatCreate(BaseModel):
    prompt: str
    conversation_id: str | None = None  # continue an existing conversation
    # Per-conversation `main` override from the picker: the provider and a model on it.
    endpoint_id: str | None = None
    model: str | None = None
    # Existing upload ids (the client uploads first via POST /uploads). They go to the
    # model for this turn and are enrolled in the knowledge base.
    attachment_ids: list[str] = []
    # Paths named with `@`, relative to the run's workspace. A reference only: the model
    # reads what it wants, so a reference can't go stale in history like a pasted copy.
    file_refs: list[str] = []
    # Marks a fresh conversation as a scratch thread the listing hides (compare panes);
    # ignored when continuing one.
    ephemeral: bool = False
    # Files a fresh conversation in the Private area, which must be open; ignored when
    # continuing one.
    private: bool = False
    # The project a new thread is filed under (it works in that folder); ignored when continuing.
    project_id: str | None = None
    # Folders of the operator's machine a new thread is given; ignored when continuing one,
    # which takes them through `routes/thread_folders.py`. Refused to an API token.
    folders: list[NewFolder] = []
    # How far the model may go, from this turn on. Persisted on the thread so switching is
    # a plain send and a reload keeps it. Absent means the thread's current level (new
    # threads get the default), so a client unaware of levels keeps working.
    permission_level: PermissionLevel | None = None
    # The agent this thread runs (`services/agents`); persists and may change on any send.
    # Absent keeps the thread's, new threads get the default.
    agent: str | None = None
    # The effort this thread's chat turns run at, persisted like the level. Absent keeps
    # the thread's; "" clears it back to the endpoint's.
    effort: ThinkingEffort | Literal[""] | None = None
    # Set when the operator resumes a bound-stopped turn ("Continue" under a stop marker):
    # the branch node id carrying the marker. Accepting retires the marker durably. Ignored
    # on a new conversation.
    continues_message_id: str | None = None
    # The slash command picked in the composer; the prompt stays the literal
    # `/review the auth route`. Not a pre-expanded prompt: the backend decides what a
    # command means, and a client-sent expansion would be a turn the operator never wrote.
    command: CommandInvocation | None = None
    # Set by a client showing none of the thread's injection rows (a fresh load), so the
    # standing context blocks are announced on this turn again.
    reshow_context: bool = False


class RestoreFiles(BaseModel):
    """Confirms the file rewind a dry run previewed (``GET /conversations/{id}/changes/rewind``)."""

    preview_token: str


class RegenerateCreate(BaseModel):
    conversation_id: str
    message_id: str  # the assistant turn to re-answer (its branch node id)
    # Optional per-turn model override — regenerate with a different provider/model.
    endpoint_id: str | None = None
    model: str | None = None
    # Put the files back to before the re-answered turn first.
    restore_files: RestoreFiles | None = None


class EditCreate(BaseModel):
    conversation_id: str
    message_id: str  # the user turn to replace (its request node id)
    prompt: str  # the edited message
    endpoint_id: str | None = None
    model: str | None = None
    # An edit is a fresh user request, so it injects attachments like a new message
    # (regenerate adds no request and takes none).
    attachment_ids: list[str] = []
    # Put the files back to before the replaced turn first.
    restore_files: RestoreFiles | None = None


class ChatCreated(BaseModel):
    run_id: str
    conversation_id: str


class ChatQueued(BaseModel):
    """A send into a busy conversation: it went into the inbox instead of starting a run."""

    conversation_id: str
    queued_message_id: str
    # The run it queued behind; None when held by something about to start one (a
    # regenerate's claim).
    run_id: str | None = None
