"""Renamed the permission levels to plan, auto and full

Revision ID: 9ed10167d70e
Revises: c1e744ceb33f
Create Date: 2026-11-07 23:00:00.000000

"""

from collections.abc import Sequence

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "9ed10167d70e"
down_revision: str | Sequence[str] | None = "c1e744ceb33f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Manual and Edit asked before acts Auto now runs inside the VM; both become Auto. Yolo is
# Full by another name.
_RENAMES = (("manual", "auto"), ("edit", "auto"), ("yolo", "full"))


def upgrade() -> None:
    """Upgrade schema."""
    for old, new in _RENAMES:
        op.execute(
            f"UPDATE conversations SET permission_level = '{new}' WHERE permission_level = '{old}'"
        )
        op.execute(
            f"UPDATE agents SET permission_ceiling = '{new}' WHERE permission_ceiling = '{old}'"
        )


def downgrade() -> None:
    """Downgrade schema."""
    # Manual and Edit can't be told apart once merged; Auto stays Auto.
    op.execute("UPDATE conversations SET permission_level = 'yolo' WHERE permission_level = 'full'")
    op.execute("UPDATE agents SET permission_ceiling = 'yolo' WHERE permission_ceiling = 'full'")
