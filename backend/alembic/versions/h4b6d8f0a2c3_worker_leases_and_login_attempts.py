"""Add worker_leases (single Telegram polling owner) and login_attempts (persistent lockout).

Both tables are new and standalone, so the migration is the same on SQLite and
PostgreSQL. Downgrade drops them (they only hold transient coordination state).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "h4b6d8f0a2c3"
down_revision: Union[str, None] = "g3b5d7f9a1c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "worker_leases",
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("owner_id", sa.String(100), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "login_attempts",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("window_started_at", sa.DateTime(), nullable=False),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("login_attempts")
    op.drop_table("worker_leases")
