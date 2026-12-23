"""Kept a draft when the cached message it answers goes

Revision ID: d3a6f18b5c20
Revises: b7d20f9c6e14
Create Date: 2026-12-22 23:45:00.000000

"""
from collections.abc import Sequence

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'd3a6f18b5c20'
down_revision: str | Sequence[str] | None = 'b7d20f9c6e14'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The key was made without a name, and dropping one takes a name.
_NAMES = {'fk': 'fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s'}
_KEY = 'fk_mail_drafts_in_reply_to_id_mail_messages'


def upgrade() -> None:
    """Upgrade schema. A suggested reply whose message is gone already goes with it here: the new
    key would keep it as if the operator had written it."""
    op.execute(
        "DELETE FROM mail_drafts WHERE kind = 'suggested' AND in_reply_to_id IS NOT NULL "
        + "AND in_reply_to_id NOT IN (SELECT id FROM mail_messages)"
    )
    _rule('SET NULL')


def downgrade() -> None:
    """Downgrade schema."""
    _rule('CASCADE')


def _rule(ondelete: str) -> None:
    with op.batch_alter_table('mail_drafts', schema=None, naming_convention=_NAMES) as batch_op:
        batch_op.drop_constraint(_KEY, type_='foreignkey')
        batch_op.create_foreign_key(_KEY, 'mail_messages', ['in_reply_to_id'], ['id'], ondelete=ondelete)
