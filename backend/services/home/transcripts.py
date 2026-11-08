"""Each session folder's ``.history/transcript.md``: the conversation as it stands, rewritten
after every turn so another session can read it at ``~/sessions/<id>``."""

from __future__ import annotations

import asyncio
import os
from contextlib import suppress
from pathlib import Path

from services.conversation_search import ConversationSearch

from .backend import HISTORY
from .scratch import ScratchDirs

TRANSCRIPT = Path(HISTORY) / "transcript.md"


async def write_transcript(
    search: ConversationSearch, scratch: ScratchDirs, owner_id: str, conversation_id: str
) -> None:
    """Rewrite the conversation's transcript in its session folder, private ones included."""
    transcript = await search.read(owner_id, conversation_id, include_private=True)
    if transcript is None:
        return
    title = transcript.title or "Untitled conversation"
    text = f"# {title}\n\n{transcript.text}\n"
    await asyncio.to_thread(_write, scratch.path(conversation_id), text.encode())


def _write(root: Path, data: bytes) -> None:
    """Write without following a link: the VM can plant one in the session folder."""
    root.mkdir(parents=True, exist_ok=True)
    folder, name = TRANSCRIPT.parts
    nofollow = os.O_NOFOLLOW | os.O_CLOEXEC
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | nofollow)
    try:
        with suppress(FileExistsError):
            os.mkdir(folder, 0o755, dir_fd=root_fd)
        dir_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | nofollow, dir_fd=root_fd)
        try:
            fd = os.open(
                name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | nofollow, 0o644, dir_fd=dir_fd
            )
            with os.fdopen(fd, "wb") as out:
                _ = out.write(data)
        finally:
            os.close(dir_fd)
    finally:
        os.close(root_fd)
