"""Reading a model provider's failure — which stop it is, and what to tell the operator.

Three of the engine's outcomes are decided here: a prompt that overran the context window
(a definitive ceiling, reported and never papered over), an inference server that couldn't
load the model (operator-actionable, engine-side), and which of *our own* per-turn budgets
tripped. All three reach the operator verbatim, so the sentences are as much a part of
this module as the classification.

**Why this isn't purely structural.** A cloud provider returns a machine-readable error
code, which Pydantic AI reads into an error category and ``provider_error_code``. A local
inference server — llama.cpp, LM Studio, vLLM, which is what this host mostly talks to —
returns prose the library does not recognize. So the classification is: the library's
category first, prose scan second, and the prose scan is bounded by what the HTTP status
already rules out.
"""

from __future__ import annotations

import httpx2
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelContextWindowExceededError,
    ModelHTTPError,
    ModelInvalidResponseError,
    ModelQuotaExceededError,
    ModelRequestRejectedError,
    ModelTimeoutError,
)

from runs import Run

# --- context-window overflow ------------------------------------------------------

# A provider's own code for "the prompt is bigger than the context window". A code is a
# contract the provider published; the message is prose it may reword at any time — so a
# recognized code decides on its own, without consulting the text.
_OVERFLOW_CODES = frozenset({"context_length_exceeded", "string_above_max_length"})

# Statuses an overflow can legitimately arrive as: the request was refused as malformed or
# too large. Notably *excluded* are 401/403 (auth), 404 (bad model), 429 (rate limit) and
# every 5xx — a server-side fault or a quota error is not a context ceiling no matter what
# its message happens to mention, and gating on this is what stops a rate-limit body that
# quotes token counts from stopping the run with a misleading context-window message.
_OVERFLOW_STATUSES = frozenset({400, 413, 422})

# How the common engines phrase it when there is no code to read. Matched case-insensitively
# as substrings, so each marker must be specific enough that an *unrelated* error can't
# carry it: deliberately omitted are generic phrasings ("context window", "too many tokens",
# "reduce the length") that also appear in rate-limit and validation errors.
_CONTEXT_OVERFLOW_MARKERS = (
    "context length",
    "context_length_exceeded",
    "maximum context",
    "prompt is too long",
    "exceeds context",
    "exceed context",
    "context size",
    "n_ctx",
)


def is_transient(exc: Exception) -> bool:
    """Whether sending the same request again could succeed: the server was overloaded or
    rate-limited, the attempt timed out, the connection dropped, or the stream was cut
    short. A refusal of the request itself (bad model, bad auth, a malformed prompt, an
    exhausted quota) would only fail again, and so would a tool call cut off at the
    output-token limit or a response the provider sent but no parser can read. An empty
    response is transient: the next sample usually has content."""
    if isinstance(exc, ModelQuotaExceededError | ModelRequestRejectedError):
        return False
    if isinstance(exc, ModelInvalidResponseError):
        return False
    if isinstance(exc, ModelTimeoutError):
        return True
    # The library raises a plain ModelHTTPError for a status it puts in no category.
    if isinstance(exc, ModelHTTPError):
        return exc.status_code == 429 or exc.status_code >= 500
    return isinstance(exc, ModelAPIError | httpx2.TransportError)


def is_context_overflow(exc: Exception) -> bool:
    """Whether ``exc`` is the model refusing a prompt that overran its context window.

    The library's own category answers first, then a recognized provider code. Otherwise
    the message is scanned, but only for statuses an overflow can actually arrive as — so
    a 429 or a 500 whose body happens to quote the prompt is never mistaken for one.
    """
    if isinstance(exc, ModelContextWindowExceededError):
        return True
    if not isinstance(exc, ModelHTTPError):
        return False
    if (named := exc.provider_error_code or exc.provider_error_type) is not None:
        # A code the provider published decides on its own: it is the structured signal
        # the text scan is a substitute for.
        return named.lower() in _OVERFLOW_CODES
    if exc.status_code not in _OVERFLOW_STATUSES:
        return False
    return any(marker in str(exc).lower() for marker in _CONTEXT_OVERFLOW_MARKERS)


#: The persisted stop marker for a turn that could not be brought inside the window. Exact
#: text, exported rather than repeated: the client keys its **Compact and retry** offer on
#: this string — both live (off the ``limit.notice``) and on reload (off the turn's stored
#: ``blocked_reason``) — so the two spellings can never drift apart.
CONTEXT_OVERFLOW_DETAIL = "context window exceeded"

#: The same ceiling, reached *after* this turn already folded the thread and retried. A
#: separate marker rather than a flag on the first, because it is the client's cue to
#: withhold the **Compact and retry** offer: compacting again is precisely what just
#: failed, and a button that re-sends the same oversized request is a button that lies.
CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL = "context window exceeded after compaction"


def context_limit_message(run: Run, *, compacted: bool = False) -> str:
    """The operator-facing stop message — names the model's context window (the number the
    operator needs) when known, says what the run already tried, and what is left to try.

    ``compacted`` is whether this turn *did* fold the thread and still overran. The two
    cases need different sentences: after a fold, compacting again is not the answer and
    offering it would send the operator round the same loop; before one, it is the cheapest
    thing they can do and it is one menu item away. "Start a new chat" is deliberately not
    the lead in either case — it is the one option that abandons the thread, and it was
    reading as the recommendation."""
    window = run.context_window
    ceiling = f" of {window:,} tokens" if window else ""
    if compacted:
        return (
            f"This turn still exceeded the model's context window{ceiling} after its earlier "
            "messages were folded into a summary. Edit or rewind to remove content — or "
            "start a new chat — to keep going."
        )
    return (
        f"This conversation reached the model's context window{ceiling} and can't continue. "
        "Compact now (in the conversation menu) folds the earlier turns into a summary; "
        "editing or rewinding removes them outright."
    )


# --- the engine couldn't load the model -------------------------------------------

# On-demand inference servers (LM Studio, llama.cpp, …) reject a request for a model they
# couldn't bring up with a terse, mechanical message — and no error code, since these are
# the servers that don't publish one. The most common cause here is a side-by-side compare
# firing two *unloaded* models at once: the server can only cold-load one at a time, so the
# second aborts.
_MODEL_LOAD_MARKERS = ("failed to load model", "engine protocol startup was aborted")


def model_load_hint(exc: ModelHTTPError) -> str | None:
    """An operator-actionable message if ``exc`` is an engine model-load failure, else
    ``None`` (leave other HTTP errors with their own detail). The fix is engine-side, so
    the hint points there rather than implying an app bug."""
    if not any(marker in str(exc).lower() for marker in _MODEL_LOAD_MARKERS):
        return None
    model = exc.model_name or "the selected model"
    return (
        f"Couldn't load {model!r} on its inference server. Load it before use — in "
        "LM Studio, pre-load each model you want to compare, or raise “Max loaded "
        "models” / enable JIT so the server can hold more than one at once."
    )
