"""Added the server's id of a cached message

Revision ID: b8c4d17e60f3
Revises: e3b91f4d72a8
Create Date: 2026-12-29 13:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'b8c4d17e60f3'
down_revision: str | Sequence[str] | None = 'e3b91f4d72a8'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # A database stamped at an earlier revision than its schema already has it.
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('mail_messages')}
    if 'server_id' not in columns:
        with op.batch_alter_table('mail_messages', schema=None) as batch_op:
            batch_op.add_column(sa.Column('server_id', sa.String(), nullable=True))
            batch_op.create_index(
                batch_op.f('ix_mail_messages_server_id'), ['server_id'], unique=False
            )
    # Everywhere but IMAP, whose uids belong to one folder, the uid is that id.
    op.execute(
        """UPDATE mail_messages SET server_id = uid WHERE account_id IN
        (SELECT id FROM mail_accounts WHERE provider != 'imap')"""
    )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('mail_messages', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_mail_messages_server_id'))
        batch_op.drop_column('server_id')
