"""Added the limit behind a filed report

Revision ID: f5a2c81e9d40
Revises: c0f4a81d6e37
Create Date: 2026-12-23 16:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'f5a2c81e9d40'
down_revision: str | Sequence[str] | None = 'c0f4a81d6e37'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # A database stamped at an earlier revision than its schema already has it.
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('subagent_records')}
    if 'filed_cause' not in columns:
        with op.batch_alter_table('subagent_records', schema=None) as batch_op:
            batch_op.add_column(sa.Column('filed_cause', sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('subagent_records', schema=None) as batch_op:
        batch_op.drop_column('filed_cause')
