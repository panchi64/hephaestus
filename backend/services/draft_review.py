"""What the operator reviews before publishing a draft, and the digest that binds Publish
to it.

The agent can rewrite a draft at any moment, so a publish names the digest of the bytes the
operator reviewed and is refused when the draft no longer has it.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace

from core.exceptions import NotFoundError, StaleDraftError


@dataclass(frozen=True, slots=True)
class ReviewField:
    """One line of a review. ``risky`` marks what widens what the agent may do unasked."""

    label: str
    value: str | tuple[str, ...]
    risky: bool = False


@dataclass(frozen=True, slots=True)
class DraftReview:
    """A draft as the operator reviews it before publishing."""

    name: str
    digest: str
    fields: tuple[ReviewField, ...]
    body: str
    files: tuple[str, ...] = ()


def draft_digest(files: Mapping[str, bytes]) -> str:
    """A sha256 over every path and its bytes, independent of the mapping's order."""
    digest = hashlib.sha256()
    for path in sorted(files):
        data = files[path]
        for part in (path.encode(), data):
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)
    return digest.hexdigest()


def text_digest(name: str, text: str) -> str:
    """The digest of a one-file draft."""
    return draft_digest({name: text.encode()})


def require_digest(name: str, actual: str, reviewed: str) -> None:
    """Raises:
    StaleDraftError: the draft's bytes are not the ones the operator reviewed.
    """
    if actual != reviewed:
        raise StaleDraftError(
            f"The draft {name!r} changed since you reviewed it.", hint="Review it again."
        )


async def discard_published(discard: Callable[[str], None], name: str) -> None:
    """Remove a draft just published. The agent may have removed it first; the publish
    happened either way, so that is no failure."""
    with suppress(NotFoundError):
        await asyncio.to_thread(discard, name)


def replacing(review: DraftReview, what: str | None) -> DraftReview:
    """``review`` saying it replaces ``what``, the published one of its name, if any."""
    if what is None:
        return review
    field = ReviewField("Replaces", what, risky=True)
    return replace(review, fields=ordered([field, *review.fields]))


def ordered(fields: list[ReviewField]) -> tuple[ReviewField, ...]:
    """Risky fields first, each group in the order given."""
    return tuple(sorted(fields, key=lambda f: not f.risky))
