"""Added what an agent owes to sub-agents

Revision ID: e2b7c95d1f48
Revises: c4d81f7a2e96
Create Date: 2026-12-22 14:20:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'e2b7c95d1f48'
down_revision: str | Sequence[str] | None = 'c4d81f7a2e96'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ADDED = ('filed_status', 'standing_status')


def upgrade() -> None:
    """Add the columns, unless a database restamped before ``a6e9f8da8606`` has them already."""
    found = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('subagent_records')}
    with op.batch_alter_table('subagent_records', schema=None) as batch_op:
        for name in _ADDED:
            if name not in found:
                batch_op.add_column(sa.Column(name, sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('subagent_records', schema=None) as batch_op:
        for name in reversed(_ADDED):
            batch_op.drop_column(name)
