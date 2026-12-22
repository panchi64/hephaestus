"""The comparison behind every "covered, or listed with a reason" test."""

from __future__ import annotations

from collections.abc import Iterable


def assert_accounted(uncovered: Iterable[str], listed: Iterable[str]) -> None:
    """Everything not covered is listed, and nothing else is: an entry whose thing is gone, or
    has since been covered, fails like a missing one."""
    found, named = set(uncovered), set(listed)
    assert sorted(found - named) == [], "neither covered nor listed with a reason"
    assert sorted(named - found) == [], "listed, but gone or already covered"
