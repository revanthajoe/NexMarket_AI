"""Persist campaign pipeline execution state (run id, owner, heartbeat, step, failure reason).

Eight nullable columns on campaigns; existing rows simply have no run recorded.
batch_alter_table keeps SQLite happy; on PostgreSQL it is a plain ALTER TABLE.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "j6d8f0b2c4e6"
down_revision: Union[str, None] = "i5c7e9a1b3d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (
    ("pipeline_run_id", sa.String(36)),
    ("pipeline_owner", sa.String(64)),
    ("pipeline_state", sa.String(20)),
    ("pipeline_started_at", sa.DateTime()),
    ("last_heartbeat_at", sa.DateTime()),
    ("current_step", sa.String(50)),
    ("pipeline_finished_at", sa.DateTime()),
    ("failure_reason", sa.String(500)),
)


def upgrade() -> None:
    with op.batch_alter_table("campaigns") as batch:
        for name, type_ in _COLUMNS:
            batch.add_column(sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("campaigns") as batch:
        for name, _ in reversed(_COLUMNS):
            batch.drop_column(name)
