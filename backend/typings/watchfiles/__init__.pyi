import asyncio
from collections.abc import AsyncGenerator, Callable
from enum import IntEnum
from pathlib import Path

import anyio

class Change(IntEnum):
    added = 1
    modified = 2
    deleted = 3

def awatch(
    *paths: Path | str,
    watch_filter: Callable[[Change, str], bool] | None = ...,
    debounce: int = 1_600,
    step: int = 50,
    stop_event: anyio.Event | asyncio.Event | None = None,
    rust_timeout: int | None = None,
    yield_on_timeout: bool = False,
    debug: bool | None = None,
    raise_interrupt: bool | None = None,
    force_polling: bool | None = None,
    poll_delay_ms: int = 300,
    recursive: bool = True,
    ignore_permission_denied: bool | None = None,
) -> AsyncGenerator[set[tuple[Change, str]]]: ...
