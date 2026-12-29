"""Cleared labels stored by name

Revision ID: e3b91f4d72a8
Revises: a7d2e60c4b19
Create Date: 2026-12-29 12:00:00.000000

"""
from collections.abc import Sequence

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'e3b91f4d72a8'
down_revision: str | Sequence[str] | None = 'a7d2e60c4b19'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # They now hold ids too, and the next sync fills them in again.
    op.execute('UPDATE mail_messages SET labels_enc = NULL')


def downgrade() -> None:
    """Downgrade schema."""
    op.execute('UPDATE mail_messages SET labels_enc = NULL')
