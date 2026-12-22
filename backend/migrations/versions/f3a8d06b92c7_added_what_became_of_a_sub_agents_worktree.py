"""Added what became of a sub-agent's worktree

Revision ID: f3a8d06b92c7
Revises: e2b7c95d1f48
Create Date: 2026-12-22 18:40:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'f3a8d06b92c7'
down_revision: str | Sequence[str] | None = 'e2b7c95d1f48'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the column, unless a database restamped before ``a6e9f8da8606`` has it already."""
    found = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('subagent_records')}
    if 'worktree_outcome' in found:
        return
    with op.batch_alter_table('subagent_records', schema=None) as batch_op:
        batch_op.add_column(sa.Column('worktree_outcome', sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('subagent_records', schema=None) as batch_op:
        batch_op.drop_column('worktree_outcome')
