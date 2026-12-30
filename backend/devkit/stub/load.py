"""A stub that takes time, and more of it when asked for several things at once.

Off by default. Turned on, it reads prompts and writes replies at a set speed, serves so
many requests at once without slowing any, and does a fraction of that work beyond them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from contextlib import contextmanager

from pydantic import BaseModel, JsonValue

_SLICE_S = 0.05
#: How much faster a prompt is read than a reply is written.
_READ_FACTOR = 15.0


class LoadSpec(BaseModel):
    #: Tokens written a second by a request on its own; 0 turns the pacing off.
    tokens_per_s: float = 0.0
    #: How many requests run at full speed together.
    good_at: int = 1
    #: The share of its full work the server still does with more than that.
    beyond: float = 0.2


class Load:
    def __init__(self) -> None:
        self.spec: LoadSpec = LoadSpec()
        self.open: int = 0
        self.most_open: int = 0

    def set(self, spec: LoadSpec) -> None:
        self.spec = spec
        self.most_open = self.open

    def state(self) -> dict[str, JsonValue]:
        return {**self.spec.model_dump(), "open": self.open, "most_open": self.most_open}

    @contextmanager
    def request(self) -> Generator[None]:
        self.open += 1
        self.most_open = max(self.most_open, self.open)
        try:
            yield
        finally:
            self.open -= 1

    async def read(self, tokens: float) -> None:
        await self._spend(tokens / _READ_FACTOR)

    async def write(self, tokens: float) -> None:
        await self._spend(tokens)

    async def _spend(self, tokens: float) -> None:
        while tokens > 0 and self.spec.tokens_per_s > 0:
            crowded = self.open > self.spec.good_at
            share = self.spec.good_at * self.spec.beyond / self.open if crowded else 1.0
            speed = self.spec.tokens_per_s * share
            pause = min(_SLICE_S, tokens / speed)
            await asyncio.sleep(pause)
            tokens -= pause * speed


def prompt_tokens(messages: JsonValue) -> tuple[int, int]:
    """Roughly how many tokens a request's messages hold, and how many of those the last
    one adds: a server with a prompt cache reads only that one."""
    if not isinstance(messages, list) or not messages:
        return 16, 16
    sizes = [max(1, len(str(message)) // 4) for message in messages]
    return sum(sizes), sizes[-1] if len(sizes) > 1 else sizes[0]
