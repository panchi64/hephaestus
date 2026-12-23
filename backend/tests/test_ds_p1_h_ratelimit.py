"""A rate limiter forgets the keys whose buckets have refilled."""

from __future__ import annotations

import pytest

from core.exceptions import RateLimitedError
from core.ratelimit import RateLimiter


def test_idle_keys_are_not_retained():
    clock = [0.0]
    limiter = RateLimiter(rate_per_second=1.0, burst=2, now=lambda: clock[0])
    for n in range(100):
        limiter.check(f"10.0.0.{n}")

    clock[0] = 10.0
    limiter.check("active")

    assert limiter.tracked == 1


def test_a_bucket_still_refilling_survives_a_sweep():
    clock = [0.0]
    limiter = RateLimiter(rate_per_second=1.0, burst=2, now=lambda: clock[0])
    limiter.check("idle")
    clock[0] = 1.5
    limiter.check("hot")
    limiter.check("hot")

    clock[0] = 2.0
    limiter.check("other")

    assert limiter.tracked == 2  # "idle" refilled; "hot" holds half a token
    with pytest.raises(RateLimitedError) as excinfo:
        limiter.check("hot")
    assert excinfo.value.retry_after_s == pytest.approx(0.5)


def test_a_limiter_that_never_refills_keeps_its_keys():
    clock = [0.0]
    limiter = RateLimiter(rate_per_second=0.0, burst=1, now=lambda: clock[0])
    limiter.check("a")

    clock[0] = 1e9
    limiter.check("b")

    with pytest.raises(RateLimitedError):
        limiter.check("a")
