"""Record real lead outcomes (converted yes/no) so the lead model can be retrained on ACTUAL labels.

Two nullable columns on lead_scores; existing rows simply have no outcome yet. batch_alter_table
keeps SQLite happy; on PostgreSQL it is a plain ALTER TABLE.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "i5c7e9a1b3d5"
down_revision: Union[str, None] = "h4b6d8f0a2c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("lead_scores") as batch:
        batch.add_column(sa.Column("converted", sa.Boolean(), nullable=True))
        batch.add_column(sa.Column("outcome_recorded_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("lead_scores") as batch:
        batch.drop_column("outcome_recorded_at")
        batch.drop_column("converted")
