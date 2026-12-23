"""Reading several streams as one."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from enum import Enum
from typing import Final

from core.tasks import STOP_TIMEOUT_S, cancel_and_wait


class _End(Enum):
    END = "END"


_END: Final = _End.END


async def merge[T](*sources: AsyncGenerator[T]) -> AsyncGenerator[T]:
    """Every source's items as they come, until any one of them ends; then all are closed.

    Each source is read one item ahead, so a busy one can't hold up another, and a caller
    that stops reading leaves the rest waiting in the sources."""

    async def step(source: AsyncGenerator[T]) -> T | _End:
        return await anext(source, _END)

    steps = {asyncio.create_task(step(source)): source for source in sources}
    try:
        while True:
            _ = await asyncio.wait(steps, return_when=asyncio.FIRST_COMPLETED)
            # In the order they were asked, so a source just read goes behind the others.
            for task in [task for task in steps if task.done()]:
                source = steps.pop(task)
                item = task.result()
                if item is _END:
                    return
                yield item
                steps[asyncio.create_task(step(source))] = source
    finally:
        for task in steps:
            await cancel_and_wait(task, STOP_TIMEOUT_S)
        for source in sources:
            await source.aclose()
