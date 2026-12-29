"""Added the unfinished label renames of a mail account

Revision ID: c4e7a92b15d8
Revises: b8c4d17e60f3
Create Date: 2026-12-29 14:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c4e7a92b15d8'
down_revision: str | Sequence[str] | None = 'b8c4d17e60f3'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # A database stamped at an earlier revision than its schema already has it.
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('mail_accounts')}
    if 'unfinished_renames_enc' not in columns:
        with op.batch_alter_table('mail_accounts', schema=None) as batch_op:
            batch_op.add_column(sa.Column('unfinished_renames_enc', sa.String(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('mail_accounts', schema=None) as batch_op:
        batch_op.drop_column('unfinished_renames_enc')
