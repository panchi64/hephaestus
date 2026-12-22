"""Added the server's cancellations of a synced event

Revision ID: c4e1a97d3b52
Revises: f3a8d06b92c7
Create Date: 2026-12-22 21:10:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c4e1a97d3b52'
down_revision: str | Sequence[str] | None = 'f3a8d06b92c7'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the column, unless a database restamped before ``a6e9f8da8606`` has it already."""
    found = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('calendar_events')}
    if 'remote_exdates' in found:
        return
    with op.batch_alter_table('calendar_events', schema=None) as batch_op:
        batch_op.add_column(sa.Column('remote_exdates', sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('calendar_events', schema=None) as batch_op:
        batch_op.drop_column('remote_exdates')
