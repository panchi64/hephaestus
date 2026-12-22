"""The meta-loop — what we own *around* the agent's within-turn reasoning.

Two independent mechanisms:

- :class:`LoopBreaker` is **always on**. It watches the tool calls a turn makes
  and aborts when the agent repeats an identical call *and gets an identical
  answer* instead of converging — a no-progress guard the model can't talk its
  way past.
- The **verifier** is opt-in. After a turn produces an answer, a judge (the
  utility model, or an injected stub) decides whether the request was actually
  satisfied; if not, the engine makes a single bounded corrective re-attempt.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from typing import overload

from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.output import OutputSpec
from pydantic_ai.settings import ModelSettings

from core.untrusted import without_nonces, wrap_untrusted
from prompts.utility import JUDGE_INSTRUCTIONS

#: Tools that watch something move, so the same answer twice is waiting rather than a loop.
_WATCHING_TOOLS = frozenset({"shell_check_command", "agents_list"})
WATCHING_REPEAT_THRESHOLD = 10


@overload
def make_utility_agent(model: Model, *, name: str, instructions: str) -> Agent[None, str]: ...
@overload
def make_utility_agent[OutputT](
    model: Model, *, name: str, output_type: OutputSpec[OutputT], instructions: str
) -> Agent[None, OutputT]: ...
def make_utility_agent[OutputT](
    model: Model,
    *,
    name: str,
    output_type: OutputSpec[OutputT] | None = None,
    instructions: str,
) -> Agent[None, OutputT] | Agent[None, str]:
    """Build a one-shot agent on the cheap utility model for background work — a
    judge, a namer, a summarizer. ``name`` labels its calls in the trace views.
    Per-call knobs like reasoning-off ``model_settings`` are passed to
    ``agent.run(...)``, not baked in here."""
    if output_type is None:
        return Agent(model, name=name, output_type=str, instructions=instructions)
    return Agent(model, name=name, output_type=output_type, instructions=instructions)


class LoopDetected(Exception):
    """Raised when a turn repeats an identical tool call without progressing."""

    def __init__(self, tool_name: str) -> None:
        super().__init__(f"repeated the same call to {tool_name!r} without progress")
        self.tool_name: str = tool_name


class LoopBreaker:
    """Counts a turn's identical tool calls **that came back identical**, and trips at a
    repeat threshold.

    The answer is half the signature: identical arguments are not identical work when the
    result depends on state the agent does not own, such as a browser ``snapshot()``.
    """

    def __init__(self, *, repeat_threshold: int = 3) -> None:
        #: signature → how many times in a row it has come back with the same answer.
        self._counts: dict[tuple[str, str], int] = {}
        #: signature → the answer it last produced, which the next result is compared to.
        self._answers: dict[tuple[str, str], str] = {}
        #: tool call id → the signature awaiting its result.
        self._pending: dict[str, tuple[str, str]] = {}
        self._threshold: int = repeat_threshold

    def check(self, name: str, args: Mapping[str, object], tool_call_id: str = "") -> None:
        """Record a tool call about to run; raise :class:`LoopDetected`, before it runs, if
        it would repeat a settled, unchanging answer once too often."""
        signature = (name, json.dumps(args, sort_keys=True, default=str))
        threshold = self._threshold
        if name in _WATCHING_TOOLS:
            threshold = max(threshold, WATCHING_REPEAT_THRESHOLD)
        if self._counts.get(signature, 0) >= threshold - 1:
            raise LoopDetected(name)
        self._pending[tool_call_id] = signature

    def observe(self, tool_call_id: str, answer: object) -> None:
        """Settle the call ``tool_call_id`` with what it returned; an answer that differs
        from this signature's last one resets its count."""
        signature = self._pending.pop(tool_call_id, None)
        if signature is None:
            return
        fingerprint = _fingerprint(answer)
        if self._answers.get(signature) == fingerprint:
            self._counts[signature] = self._counts.get(signature, 1) + 1
        else:
            self._answers[signature] = fingerprint
            self._counts[signature] = 1


def _fingerprint(answer: object) -> str:
    """A stable stand-in for one tool result, hashed so a turn's output isn't held twice."""
    try:
        rendered = json.dumps(answer, sort_keys=True, default=repr)
    except TypeError, ValueError:  # pragma: no cover — `default=repr` handles the rest
        rendered = repr(answer)
    stable = without_nonces(rendered)
    return hashlib.sha256(stable.encode("utf-8", "replace")).hexdigest()


class Verdict(BaseModel):
    """A judge's call on whether a response satisfied the request."""

    ok: bool
    reason: str = ""


# A judge inspects (request, answer) and rules on whether the task was done.
Judge = Callable[[str, str], Awaitable[Verdict]]


def make_utility_judge(model: Model, *, model_settings: ModelSettings | None = None) -> Judge:
    """The default judge — asks the given utility model whether the task was
    satisfied. The model is resolved from the registry's ``utility`` role by the
    caller, so the judge itself carries no resolution dependency. ``model_settings``
    carries that model's reasoning-off settings (best-effort, like the namer's): the
    judge is background work that needn't reason, so request it off — a runtime that
    honors the lever answers faster, and the structured ``Verdict`` output is parsed
    from the tool call regardless of any reasoning the model emits anyway."""

    async def judge(request: str, answer: str) -> Verdict:
        agent = make_utility_agent(
            model, name="judge", output_type=Verdict, instructions=JUDGE_INSTRUCTIONS
        )
        # The answer can quote pages and files the agent read, so the judge reads it fenced.
        result = await agent.run(
            f"Request:\n{request}\n\nResponse:\n{wrap_untrusted(answer, source='the answer')}",
            model_settings=model_settings,
        )
        return result.output

    return judge
