"""Background commands that announce their own end.

The shell's job wrapper publishes ``status.json`` in a job's folder, inside the thread's
session folder. A machine's processes write there, so the host reads it following no link,
size-capped, and takes it as data.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from core.periodic import PeriodicTask
from core.serde import parse_json
from services.home.within import read_within
from services.shapes import as_dict, as_int

logger = logging.getLogger(__name__)

#: Past this the oldest is dropped: a server that never exits would otherwise stay for good.
MAX_WATCHED = 64
#: How long a pending command keeps its machine from being reaped.
KEEPALIVE_S = 2 * 60 * 60.0
_POLL_S = 2.0
_STATUS_MAX_BYTES = 4096
_COMMAND_CHARS = 200
_QUOTED_EXIT = re.compile(r"(?i)\b(exit code)\s+(?=-?\d)")


class Announce(Protocol):
    """Delivers a notice to a thread; ``wake`` asks for a turn if the thread is idle."""

    async def __call__(
        self, owner_id: str, conversation_id: str, text: str, *, wake: bool
    ) -> None: ...


class Machines(Protocol):
    def touch(self, key: str) -> None: ...

    def on_end(self, hook: Callable[[str], None]) -> None: ...


@dataclass(eq=False, slots=True)
class WatchedCommand:
    owner_id: str
    conversation_id: str
    key: str
    #: The session folder's own host path, which the machine can't swap for a link.
    root: Path
    #: The job's folder, relative to ``root``.
    folder: str
    command_id: str
    command: str
    started: float
    #: A tool call is reading the command's status, so its end isn't announced meanwhile.
    held: bool = False
    #: Its machine was deleted or restarted.
    ended: bool = False


class CommandWatch:
    def __init__(
        self,
        announce: Announce,
        machines: Machines | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._announce: Announce = announce
        self._machines: Machines | None = machines
        self._clock: Callable[[], float] = clock
        self._pending: dict[tuple[str, str], WatchedCommand] = {}
        self._task: PeriodicTask = PeriodicTask(
            "command-watch",
            interval_s=_POLL_S,
            work=self.sweep,
            logger=logger,
            log_level=logging.WARNING,
        )
        if machines is not None:
            machines.on_end(self._machine_ended)

    async def start(self) -> None:
        await self._task.start()

    async def stop(self) -> None:
        await self._task.stop()

    def watch(
        self,
        *,
        owner_id: str,
        conversation_id: str,
        key: str,
        root: Path,
        folder: str,
        command_id: str,
        command: str,
    ) -> None:
        self._pending[key, command_id] = WatchedCommand(
            owner_id,
            conversation_id,
            key,
            root,
            folder,
            command_id,
            command,
            started=self._clock(),
        )
        while len(self._pending) > MAX_WATCHED:
            oldest = next(iter(self._pending))
            logger.info("command-watch: too many pending, no longer watching %s", oldest[1])
            del self._pending[oldest]

    def hold(self, key: str, command_id: str) -> WatchedCommand | None:
        entry = self._pending.get((key, command_id))
        if entry is not None:
            entry.held = True
        return entry

    def release(self, entry: WatchedCommand) -> None:
        entry.held = False

    def forget(self, key: str, command_id: str) -> None:
        _ = self._pending.pop((key, command_id), None)

    def _machine_ended(self, key: str) -> None:
        for entry in self._pending.values():
            if entry.key == key:
                entry.ended = True

    async def sweep(self) -> None:
        for where, entry in list(self._pending.items()):
            elapsed = self._clock() - entry.started
            if self._machines is not None and not entry.ended and elapsed < KEEPALIVE_S:
                self._machines.touch(entry.key)
            if entry.held:
                continue
            code = await asyncio.to_thread(_exit_code, entry)
            # A tool call may have taken it while the file was read.
            if self._pending.get(where) is not entry or entry.held:
                continue
            if code is None and not entry.ended:
                continue
            del self._pending[where]
            try:
                await self._announce(
                    entry.owner_id,
                    entry.conversation_id,
                    _notice(entry, code, elapsed),
                    wake=code is not None,
                )
            except Exception:  # one thread's failure must not drop the others' notices
                logger.warning(
                    "command-watch: could not announce %s", entry.command_id, exc_info=True
                )


def _exit_code(entry: WatchedCommand) -> int | None:
    """The published exit status, or None while there is none to trust."""
    found = read_within(entry.root, f"{entry.folder}/status.json", limit=_STATUS_MAX_BYTES + 1)
    if found is None or len(found[0]) > _STATUS_MAX_BYTES:
        return None
    try:
        status = as_dict(parse_json(found[0]))
    except ValueError, RecursionError:
        return None
    code = as_int(status.get("exit_code")) if status is not None else None
    return code if code is not None and 0 <= code <= 255 else None


def _took(total: int) -> str:
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {seconds}s" if minutes else f"{seconds}s"


def _notice(entry: WatchedCommand, code: int | None, elapsed: float) -> str:
    command = " ".join(entry.command.split())
    if len(command) > _COMMAND_CHARS:
        command = command[: _COMMAND_CHARS - 1] + "…"
    took = _took(int(elapsed))
    # The UI reads the last "exit code <n>" in the text, so the command is quoted first.
    if code is None:
        command = _QUOTED_EXIT.sub(r"\1: ", command)
        head = f"Background command `{entry.command_id}` ended with its computer."
        tail = (
            f"It ran for {took}; its exit code and result are unknown. `shell_check_command` "
            + "with that ID has what it wrote, and may still call it running."
        )
    else:
        head = f"Background command `{entry.command_id}` finished."
        tail = (
            f"It ended with exit code {code} after {took}. "
            + "`shell_check_command` with that ID has its output."
        )
    return f"{head}\nCommand: {command}\n{tail}"
