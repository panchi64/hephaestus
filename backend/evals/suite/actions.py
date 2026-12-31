"""What the eval does as the operator besides typing: steer or cancel a running turn, edit
a project file under the agent, put a finished turn back, compact the thread."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import ClassVar

import httpx2
from pydantic import BaseModel, ConfigDict, ValidationError

from evals.drive.client import Policy, Queued
from evals.drive.instance import Instance, read
from evals.drive.timeline import Turn
from runs.events.tools import ToolCompleted, ToolStarted
from runs.events.union import EventBody

from .evidence import PutBack, Skipped
from .spec import Action

_AFTER = "after_turn"
_FOLD_TIMEOUT_S = 600.0


class _Message(BaseModel):
    id: str
    role: str


class _Thread(BaseModel):
    messages: list[_Message]


class _SkippedIn(Skipped):
    """A skip as the route sends it, ``projectId`` and any later field ignored."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True)


class _FoldStarted(BaseModel):
    run_id: str


class _PutBackOut(BaseModel):
    reverted: int
    skipped: list[_SkippedIn]


class Actor:
    """Fires one turn's actions when their trigger matches, each once."""

    def __init__(
        self,
        driver: Instance,
        actions: list[Action],
        conversation_id: str,
        project: Path | None,
        log: list[str],
    ) -> None:
        self._driver: Instance = driver
        self._pending: list[Action] = [a for a in actions if a.at != _AFTER]
        self._after: list[Action] = [a for a in actions if a.at == _AFTER]
        self._conversation_id: str = conversation_id
        self._project: Path | None = project
        self._log: list[str] = log
        self._timers: list[asyncio.Task[None]] = []
        self._args: dict[str, str] = {}
        self.run_id: str = ""
        self.cancelled: bool = False
        self.put_backs: list[PutBack] = []
        self.folds: int = 0

    def start(self, run_id: str) -> None:
        self.run_id = run_id
        for action in [a for a in self._pending if a.at.startswith("seconds:")]:
            delay = float(action.at.removeprefix("seconds:"))
            self._timers.append(asyncio.create_task(self._wait(delay, action)))

    async def _wait(self, delay: float, action: Action) -> None:
        await asyncio.sleep(delay)
        await self._fire(action)

    async def on_frame(self, body: EventBody) -> None:
        if isinstance(body, ToolStarted):
            self._args[body.tool_call_id] = json.dumps(body.args)
            trigger = "tool:"
        elif isinstance(body, ToolCompleted):
            trigger = "done:"
        else:
            return
        args = self._args.get(body.tool_call_id, "")
        for action in list(self._pending):
            if (trigger == "tool:" and action.at == "first_tool") or (
                action.at.startswith(trigger)
                and body.name.startswith(action.at.removeprefix(trigger))
                and (action.args_contain is None or action.args_contain in args)
            ):
                await self._fire(action)

    async def _fire(self, action: Action) -> None:
        if action not in self._pending:
            return
        self._pending.remove(action)
        # The turn can end between the trigger and the request; that is logged, not fatal.
        try:
            await self._do(action)
        except (httpx2.HTTPError, OSError, ValidationError) as exc:
            self._log.append(f"{action.do} at {action.at} failed: {exc}")

    async def _do(self, action: Action) -> None:
        match action.do:
            case "cancel":
                await self._driver.client.cancel(self.run_id)
                self.cancelled = True
                self._log.append(f"cancelled the turn at {action.at}")
            case "steer":
                sent = await self._driver.client.post(action.text, self._conversation_id)
                landed = (
                    "queued into the running turn" if isinstance(sent, Queued) else "started a turn"
                )
                self._log.append(f"steered at {action.at}: {action.text!r} ({landed})")
            case "write_file":
                if self._project is None:
                    raise OSError("no project to write into")
                with (self._project / action.path).open("a") as handle:
                    _ = handle.write(action.text)
                self._log.append(f"edited {action.path} at {action.at}: appended {action.text!r}")
            case "put_back":
                await self._put_back()
            case "compact":
                await self._compact()

    async def _compact(self) -> None:
        response = await self._driver.http.post(f"/conversations/{self._conversation_id}/compact")
        started = read(response, _FoldStarted)
        fold = await self._driver.follow(
            started.run_id, Turn(prompt=""), Policy(), timeout_s=_FOLD_TIMEOUT_S
        )
        if fold.ended != "done":
            raise OSError(f"the fold ended {fold.ended}: {fold.detail}")
        self.folds += 1
        self._log.append("compacted the thread")

    async def _put_back(self) -> None:
        """Put back the turn that just ended, named by the operator message that opened it."""
        try:
            result = await self._request_put_back()
        except (httpx2.HTTPError, OSError, ValidationError) as exc:
            self.put_backs.append(PutBack(reverted=0, error=str(exc)))
            raise
        skipped = [Skipped(path=s.path, reason=s.reason) for s in result.skipped]
        self.put_backs.append(PutBack(reverted=result.reverted, skipped=skipped))
        named = [f"{s.path}: {s.reason}" for s in skipped]
        note = f"; skipped {'; '.join(named)}" if named else ""
        self._log.append(f"put the turn back: {result.reverted} files reverted{note}")

    async def _request_put_back(self) -> _PutBackOut:
        path = f"/conversations/{self._conversation_id}"
        thread = read(await self._driver.http.get(path), _Thread)
        prompts = [m.id for m in thread.messages if m.role == "user"]
        if not prompts:
            raise OSError("no operator message to put back")
        response = await self._driver.http.post(
            f"{path}/turns/put-back", json={"messageId": prompts[-1]}
        )
        return read(response, _PutBackOut)

    def stop(self) -> None:
        for timer in self._timers:
            _ = timer.cancel()

    async def finish(self) -> None:
        """The actions that wait for the turn to end."""
        for action in self._after:
            try:
                await self._do(action)
            except (httpx2.HTTPError, OSError, ValidationError) as exc:
                self._log.append(f"{action.do} after the turn failed: {exc}")
