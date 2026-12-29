"""Added the labels on a cached message

Revision ID: a7d2e60c4b19
Revises: f5a2c81e9d40
Create Date: 2026-12-28 12:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'a7d2e60c4b19'
down_revision: str | Sequence[str] | None = 'f5a2c81e9d40'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # A database stamped at an earlier revision than its schema already has it.
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('mail_messages')}
    if 'labels_enc' not in columns:
        with op.batch_alter_table('mail_messages', schema=None) as batch_op:
            batch_op.add_column(sa.Column('labels_enc', sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('mail_messages', schema=None) as batch_op:
        batch_op.drop_column('labels_enc')
