"""Added earlier reports to sub-agents

Revision ID: c4d81f7a2e96
Revises: a6e9f8da8606
Create Date: 2026-12-22 09:10:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c4d81f7a2e96'
down_revision: str | Sequence[str] | None = 'a6e9f8da8606'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the column, unless a database restamped before ``a6e9f8da8606`` has it already."""
    found = sa.inspect(op.get_bind()).get_columns('subagent_records')
    if any(column['name'] == 'earlier_reports_enc' for column in found):
        return
    with op.batch_alter_table('subagent_records', schema=None) as batch_op:
        batch_op.add_column(sa.Column('earlier_reports_enc', sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('subagent_records', schema=None) as batch_op:
        batch_op.drop_column('earlier_reports_enc')
