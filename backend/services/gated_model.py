"""A model whose requests wait for their endpoint (`runs/endpoint_gate.py`) and are reported
to the governor (`runs/governor/`).

Every link of a chain is wrapped. A run that falls back to a second server gives up its
place on the first while it waits, so two runs can't wait on each other.

**A request's timeouts start once it is admitted.** The library starts them when the request
is made, which would count the wait in line; so this model reports none, and starts the
wrapped model's itself. A timeout then also arrives here as one, instead of as a
cancellation. The wrapped model gets exactly what this one was given: `pydantic_ai.direct`
would prepare the messages again and drop a change of effort recorded in the history, which
costs the thread its prompt cache.
"""

from __future__ import annotations

import time
from abc import ABC
from collections.abc import AsyncGenerator, Generator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager, nullcontext
from dataclasses import dataclass
from typing import override

from pydantic_ai import RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
)
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models._request_timeout import RequestDeadline
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from core.text import CHARS_PER_TOKEN
from runs import Endpoint, EndpointGate
from runs.endpoint_place import Place
from runs.governor import OpenRequest
from services.model_overload import overload_reason


def _tokens(text_chars: int) -> int:
    return text_chars // CHARS_PER_TOKEN


def _written(response: ModelResponse) -> int:
    """Roughly how many tokens ``response`` holds so far."""
    chars = 0
    for part in response.parts:
        if isinstance(part, TextPart | ThinkingPart):
            chars += len(part.content)
        elif isinstance(part, ToolCallPart):
            chars += len(part.args) if isinstance(part.args, str) else len(str(part.args or ""))
    return _tokens(chars)


def _asked(messages: Sequence[ModelMessage]) -> int:
    """Roughly how many tokens of text ``messages`` hold, images and files left out."""
    chars = 0
    for message in messages:
        if isinstance(message, ModelResponse):
            chars += _written(message) * CHARS_PER_TOKEN
            continue
        chars += len(message.instructions or "")
        for part in message.parts:
            content: object = getattr(part, "content", "")
            chars += len(content) if isinstance(content, str) else 0
    return _tokens(chars)


def _prompt_tokens(messages: Sequence[ModelMessage], before: int) -> int:
    """An estimate of the prompt: the last one's size plus what was added since, else all."""
    if not before:
        return _asked(messages)
    last = next((m for m in reversed(messages) if isinstance(m, ModelRequest)), None)
    return before + (_asked([last]) if last is not None else 0)


class _Bounded(StreamedResponse, ABC):
    """Reaches the library's protected hook for a deadline on each pull of a stream."""

    @staticmethod
    def bound(stream: StreamedResponse, deadline: RequestDeadline) -> None:
        stream._enforce_request_deadline(deadline)


@dataclass(init=False)
class EndpointGatedModel(WrapperModel):
    gate: EndpointGate
    endpoint: Endpoint

    def __init__(self, wrapped: Model, gate: EndpointGate, endpoint: Endpoint) -> None:
        super().__init__(wrapped)
        self.gate = gate
        self.endpoint = endpoint

    @override
    def _start_request_deadline(
        self, model_settings: ModelSettings | None, *, stream: bool
    ) -> None:
        return None

    @contextmanager
    def _followed(self, place: Place, messages: Sequence[ModelMessage]) -> Generator[OpenRequest]:
        """Report the request made in the block, and how it failed if it did. One that ends
        without being reported as finished was stopped, which says nothing."""
        before = place.context_tokens
        request = self.gate.governor.sent(
            self.endpoint,
            context_tokens=_prompt_tokens(messages, before),
            before_tokens=before,
            interrupted=place.interrupted,
        )
        place.interrupted = False
        try:
            yield request
        except Exception as exc:
            if reason := overload_reason(exc):
                request.overloaded(reason)
            raise
        finally:
            request.discarded()

    @staticmethod
    def _finished(
        request: OpenRequest, place: Place, response: ModelResponse, first_s: float | None
    ) -> None:
        usage = response.usage
        if first_s is not None:
            place.read_s = first_s
        # Some servers report no usage; an estimate keeps them comparable with themselves.
        place.context_tokens = usage.input_tokens or request.context_tokens
        request.finished(
            context=place.context_tokens,
            cached=usage.cache_read_tokens,
            written=usage.output_tokens or _written(response),
            first_s=first_s,
        )

    @override
    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        async with self.gate.request(self.endpoint) as place:
            with self._followed(place, messages) as request:
                deadline = super()._start_request_deadline(model_settings, stream=False)
                with deadline.enforce() if deadline is not None else nullcontext():
                    response = await self.wrapped.request(
                        messages, model_settings, model_request_parameters
                    )
                self._finished(request, place, response, None)
                return response

    @override
    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[object] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        async with self.gate.request(self.endpoint) as place:
            with self._followed(place, messages) as request:
                request.probe = lambda: 0
                started = time.perf_counter()
                deadline = super()._start_request_deadline(model_settings, stream=True)
                async with AsyncExitStack() as stack:
                    with deadline.enforce() if deadline is not None else nullcontext():
                        stream = await stack.enter_async_context(
                            self.wrapped.request_stream(
                                messages, model_settings, model_request_parameters, run_context
                            )
                        )
                    if deadline is not None:
                        _Bounded.bound(stream, deadline)
                    # An event with no text in it (hidden reasoning) is still a sign of life.
                    request.probe = lambda: (
                        _written(stream.get()) + (stream.time_to_first_chunk(started) is not None)
                    )
                    yield stream
                    response = stream.get()
                    if response.state == "complete":
                        first_s = stream.time_to_first_chunk(started)
                        self._finished(request, place, response, first_s)
