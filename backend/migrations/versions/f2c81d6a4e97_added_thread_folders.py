"""Added thread folders

Revision ID: f2c81d6a4e97
Revises: d5f8b03c26e9
Create Date: 2026-12-30 16:00:00.000000

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
import sqlmodel.sql.sqltypes


revision: str = 'f2c81d6a4e97'
down_revision: str | Sequence[str] | None = 'd5f8b03c26e9'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # A database stamped at an earlier revision than its schema already has both.
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table('thread_folders'):
        _ = op.create_table('thread_folders',
        sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('owner_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('conversation_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('project_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('writable', sa.Boolean(), nullable=False),
        sa.Column('created_at', sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', 'conversation_id', 'project_id', name='uq_thread_folder')
        )
        with op.batch_alter_table('thread_folders', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_thread_folders_conversation_id'), ['conversation_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_thread_folders_owner_id'), ['owner_id'], unique=False)
            batch_op.create_index(batch_op.f('ix_thread_folders_project_id'), ['project_id'], unique=False)

    if 'one_off' not in {c['name'] for c in inspector.get_columns('projects')}:
        with op.batch_alter_table('projects', schema=None) as batch_op:
            batch_op.add_column(sa.Column('one_off', sa.Boolean(), server_default='0', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('projects', schema=None) as batch_op:
        batch_op.drop_column('one_off')

    with op.batch_alter_table('thread_folders', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_thread_folders_project_id'))
        batch_op.drop_index(batch_op.f('ix_thread_folders_owner_id'))
        batch_op.drop_index(batch_op.f('ix_thread_folders_conversation_id'))

    op.drop_table('thread_folders')
