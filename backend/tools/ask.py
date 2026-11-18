"""``ask_user_question``: the harness's multiple-choice question, deferred to the operator.

The call parks the turn (``answerer=None`` raises ``CallDeferred``), the operator answers
on the card, and the approve route hands the run the result keyed by each question's
``header`` (``services/answers.py``).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, Field
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai_harness.ask_user import AskUserToolset, Question

from runs.lanes import is_attended

from .deps import RunDeps
from .failures import unavailable


def _unique_headers(questions: list[Question]) -> list[Question]:
    headers = [q.header.casefold() for q in questions]
    if len(headers) != len(set(headers)):
        raise ValueError("each question needs its own header; answers are keyed by it")
    return questions


type Questions = Annotated[
    list[Question], Field(min_length=1, max_length=4), AfterValidator(_unique_headers)
]

#: What a call in a run nobody is watching fails with. `services/tool_policy` withholds the
#: tool from those runs; this keeps a missed case from parking a run forever.
NO_OPERATOR = "no operator is available to answer in this run, which is running unattended"


def ask_toolset() -> FunctionToolset[RunDeps]:
    """The ``ask`` category; its one tool is offered as ``ask_user_question``."""
    toolset: FunctionToolset[RunDeps] = FunctionToolset()
    harness = AskUserToolset[RunDeps](answerer=None)

    @toolset.tool(name="user_question")
    async def user_question(
        ctx: RunContext[RunDeps], questions: Questions
    ) -> dict[str, list[str]] | str:
        """Asks the operator one to four multiple-choice questions and pauses until they
        answer.

        Use it only for a decision that is theirs: a preference, a tradeoff, a request that
        reads two ways where one reading destroys something. Find out first what files,
        commands and searches can tell you. Put every open decision in one call. Give each
        question a short unique `header` and concrete options, your recommendation first
        with "(Recommended)" in its label. The operator can always type their own answer.
        Don't use it to ask permission for work they already asked for, or to ask "should
        I continue?".

        Returns each question's `header` with the labels the operator picked, or their own
        words.
        """
        if not is_attended(ctx.deps.run.kind):
            raise unavailable(NO_OPERATOR, hints=["decide with your best judgment and continue"])
        return await harness.ask_user_question(ctx, questions)

    return toolset
