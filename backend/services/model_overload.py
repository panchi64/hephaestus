"""Which model failures mean the server had more than it could take."""

from __future__ import annotations

import httpx2
from pydantic_ai.exceptions import (
    ModelConnectionError,
    ModelHTTPError,
    ModelOverloadedError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelRequestTimeout,
)

_OVERLOADED_STATUSES = frozenset({429, 503, 529})


def overload_reason(exc: BaseException) -> str | None:
    """What went wrong, when fewer requests at once could have avoided it, else None.

    Narrower than ``agent.model_errors.is_transient``: a 500 or an empty answer is worth
    another try, but it is a fault in the request or the server and not a sign of load."""
    if isinstance(exc, ModelQuotaExceededError):
        return None
    if isinstance(exc, ModelHTTPError) and exc.status_code in _OVERLOADED_STATUSES:
        return f"HTTP {exc.status_code}"
    if isinstance(exc, ModelRateLimitError | ModelOverloadedError):
        return "a refusal"
    if isinstance(exc, ModelRequestTimeout):
        return "a timeout"
    # A server that can't be connected to is down, not busy.
    if isinstance(exc, ModelConnectionError) and exc.phase in ("pool", "connect"):
        return None
    if isinstance(exc, httpx2.ConnectError | httpx2.ConnectTimeout | httpx2.PoolTimeout):
        return None
    if isinstance(exc, ModelConnectionError | httpx2.TransportError):
        return "a dropped connection"
    return None
