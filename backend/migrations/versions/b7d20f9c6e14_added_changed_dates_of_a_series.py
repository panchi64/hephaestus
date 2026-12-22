"""Added the changed dates of a series, and where an event may be on its server

Revision ID: b7d20f9c6e14
Revises: c4e1a97d3b52
Create Date: 2026-12-22 23:30:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel.sql.sqltypes
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'b7d20f9c6e14'
down_revision: str | Sequence[str] | None = 'c4e1a97d3b52'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema, leaving alone what a restamped database has already."""
    found = sa.inspect(op.get_bind())
    if not found.has_table('calendar_overrides'):
        _ = op.create_table('calendar_overrides',
        sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('event_id', sa.String(), nullable=False),
        sa.Column('original_start', sa.DateTime(), nullable=False),
        sa.Column('title_enc', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('description_enc', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('location_enc', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('starts_at', sa.DateTime(), nullable=False),
        sa.Column('ends_at', sa.DateTime(), nullable=False),
        sa.Column('timezone', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('all_day', sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(['event_id'], ['calendar_events.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('event_id', 'original_start', name='uq_calendar_overrides_date')
        )
        with op.batch_alter_table('calendar_overrides', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_calendar_overrides_event_id'), ['event_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_calendar_overrides_starts_at'), ['starts_at'], unique=False)
            batch_op.create_index(batch_op.f('ix_calendar_overrides_ends_at'), ['ends_at'], unique=False)

    columns = {c['name'] for c in found.get_columns('calendar_events')}
    if 'unsure_href' not in columns:
        with op.batch_alter_table('calendar_events', schema=None) as batch_op:
            batch_op.add_column(sa.Column('unsure_href', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    # False makes the next sync read the changed dates of a series from its unchanged copy.
    if 'changed_dates_read' not in columns:
        with op.batch_alter_table('calendar_events', schema=None) as batch_op:
            batch_op.add_column(sa.Column('changed_dates_read', sa.Boolean(), server_default='0', nullable=False))


def downgrade() -> None:
    """Downgrade schema. This deletes every changed date, and those of a calendar without a server
    have no other copy: they show again as their series has them."""
    with op.batch_alter_table('calendar_events', schema=None) as batch_op:
        batch_op.drop_column('changed_dates_read')
        batch_op.drop_column('unsure_href')

    with op.batch_alter_table('calendar_overrides', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_calendar_overrides_ends_at'))
        batch_op.drop_index(batch_op.f('ix_calendar_overrides_starts_at'))
        batch_op.drop_index(batch_op.f('ix_calendar_overrides_event_id'))

    op.drop_table('calendar_overrides')
