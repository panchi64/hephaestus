"""The review a draft gets before Publish, shared by every kind's drafts routes."""

from __future__ import annotations

from routes.camel import CamelModel
from services.draft_review import DraftReview


class ReviewFieldOut(CamelModel):
    label: str
    value: str | list[str]
    risky: bool


class DraftReviewOut(CamelModel):
    """A draft as the operator reviews it. Publish sends ``digest`` back."""

    name: str
    digest: str
    fields: list[ReviewFieldOut]
    body: str
    files: list[str]


class PublishDraftIn(CamelModel):
    """The digest of the review the operator accepted."""

    digest: str


def review_out(review: DraftReview) -> DraftReviewOut:
    return DraftReviewOut(
        name=review.name,
        digest=review.digest,
        fields=[
            ReviewFieldOut(
                label=f.label,
                value=f.value if isinstance(f.value, str) else list(f.value),
                risky=f.risky,
            )
            for f in review.fields
        ],
        body=review.body,
        files=list(review.files),
    )
