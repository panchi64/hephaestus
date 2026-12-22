"""Ends a thread's live stream once the thread is private and its viewer may not see it."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator

from fastapi import Request

from core.tasks import STOP_TIMEOUT_S, cancel_and_wait
from routes import deps

#: How often a stream asks whether its thread may still be shown, quiet or not.
LOCK_POLL_S = 0.5


async def while_visible[T](
    request: Request, conversation_id: str, source: AsyncIterator[T]
) -> AsyncGenerator[T]:
    """``source`` until ``conversation_id`` is private and the area is not open to this
    caller. A thread can be moved to Private while it is being watched, so its privacy is
    asked for as the stream runs."""
    clock = asyncio.get_running_loop().time
    ordinary_at: float | None = None

    async def hidden() -> bool:
        nonlocal ordinary_at
        if deps.private_visible(request):
            ordinary_at = None
            return False
        # An answer is held for one poll, or a streaming reply would cost a query per token.
        if ordinary_at is not None and clock() - ordinary_at < LOCK_POLL_S:
            return False
        if await deps.private_area(request).is_private(conversation_id):
            return True
        ordinary_at = clock()
        return False

    async def step() -> T:
        return await anext(source)

    pending = asyncio.create_task(step())
    try:
        while True:
            _ = await asyncio.wait({pending}, timeout=LOCK_POLL_S)
            if await hidden():
                return
            if not pending.done():
                continue
            try:
                item = pending.result()
            except StopAsyncIteration:
                return
            pending = asyncio.create_task(step())
            yield item
    finally:
        await cancel_and_wait(pending, STOP_TIMEOUT_S)
        if isinstance(source, AsyncGenerator):
            await source.aclose()
