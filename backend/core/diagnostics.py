"""How a failed tool call is worded for the model: what happened, why, and what to try.

The shape is a compiler diagnostic's, because a model reads it the way a developer reads
rustc: an ``error:`` line that names the failure, then ``cause:`` and ``help:`` lines it
can act on. A failure that is the platform's own fault carries the ``internal`` code,
which is how the live event and the reloaded transcript both tell the operator's card to
mark it.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Sequence

from core.exceptions import FieldValidationError

#: Marks a failure that is a fault in the platform rather than in the call or the
#: environment. ``is_platform_failure`` keys on it.
PLATFORM_CODE = "internal"

#: Something the call needs is not there: no VM, no workspace, a service not configured.
UNAVAILABLE_CODE = "unavailable"

#: A policy turned the call down without asking anyone: plan mode, a read-only place.
REFUSED_CODE = "refused"

#: The operator or the permission level said no.
DENIED_CODE = "denied"

#: The operator sent the call back with changes and wants a revised attempt.
REVISE_CODE = "revise"


def render_tool_error(
    what: str,
    *,
    cause: str | None = None,
    hints: Sequence[str] = (),
    code: str | None = None,
) -> str:
    """One diagnostic block: ``error[code]: what``, then the cause and each hint."""
    lines = [f"error[{code}]: {what}" if code else f"error: {what}"]
    if cause:
        lines.append(f"  cause: {cause}")
    lines.extend(f"  help: {hint}" for hint in hints)
    return "\n".join(lines)


def render_denial(
    what: str,
    *,
    operator_words: str | None = None,
    hints: Sequence[str] = (),
) -> str:
    """A call that was not run because it was denied, with the operator's own words, if
    any, on their own labelled line."""
    return _with_operator_words(DENIED_CODE, what, operator_words, hints)


def render_revision(
    what: str,
    *,
    operator_words: str | None = None,
    hints: Sequence[str] = (),
) -> str:
    """A call the operator sent back for a revised attempt, worded as ``render_denial``."""
    return _with_operator_words(REVISE_CODE, what, operator_words, hints)


def _with_operator_words(
    code: str, what: str, operator_words: str | None, hints: Sequence[str]
) -> str:
    lines = [f"error[{code}]: {what}"]
    if operator_words and operator_words.strip():
        quoted = "\n    ".join(operator_words.strip().splitlines())
        lines.append(f"  operator said: {quoted}")
    lines.extend(f"  help: {hint}" for hint in hints)
    return "\n".join(lines)


def render_rejection(what: str, exc: FieldValidationError) -> str:
    """A draft the store refused, naming the part of it to fix."""
    return render_tool_error(
        f"{what} was rejected",
        cause=f"`{exc.field}`: {exc}",
        hints=[f"fix `{exc.field}` and call again"],
    )


_URL = re.compile(r"\s*\(?https?://\S+\)?")
#: A sentence of advice to the developer, from its start to the end of the text.
_ADVICE = re.compile(r"(?:(?<=[.!?])|^)\s*(?:Consider|See the|For more|Please see)\b.*$", re.DOTALL)


def plain_error(text: str) -> str:
    """An exception's message for a model: without links or the advice a library addresses
    to the developer, which a model could take as an instruction."""
    plain = _ADVICE.sub("", _URL.sub("", text.strip())).strip().rstrip(",;:")
    return " ".join(plain.split()) or "an unexpected error"


def is_platform_failure(message: str) -> bool:
    return message.startswith(f"error[{PLATFORM_CODE}]")


def is_revision(message: str) -> bool:
    return message.startswith(f"error[{REVISE_CODE}]")


def suggest(name: str, candidates: Iterable[str]) -> str | None:
    """A ``did you mean`` hint for the closest candidate, or None when nothing is close."""
    close = difflib.get_close_matches(name, list(candidates), n=1, cutoff=0.6)
    return f"did you mean `{close[0]}`?" if close else None
