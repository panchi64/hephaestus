"""Dropped the run capacity of a model endpoint

Revision ID: d5f8b03c26e9
Revises: c4e7a92b15d8
Create Date: 2026-12-29 18:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'd5f8b03c26e9'
down_revision: str | Sequence[str] | None = 'c4e7a92b15d8'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # A database stamped at an earlier revision than its schema never had it.
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('model_endpoints')}
    if 'max_concurrent_runs' in columns:
        with op.batch_alter_table('model_endpoints', schema=None) as batch_op:
            batch_op.drop_column('max_concurrent_runs')


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('model_endpoints', schema=None) as batch_op:
        batch_op.add_column(sa.Column('max_concurrent_runs', sa.Integer(), nullable=True))
