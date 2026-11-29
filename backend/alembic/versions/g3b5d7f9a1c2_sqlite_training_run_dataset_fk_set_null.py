"""Rebuild SQLite training_runs so dataset_id uses ON DELETE SET NULL.

e1f2a3b4c5d6 only handles PostgreSQL (it is a no-op on SQLite). SQLite cannot
alter a foreign-key action in place, so this migration rebuilds the small
table. It is a separate revision (not an edit of e1f2a3b4c5d6) so databases
that already applied e1f2a3b4c5d6 still receive the change. PostgreSQL is
untouched here.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "g3b5d7f9a1c2"
down_revision: Union[str, None] = "f2a4c6e8b0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _current_dataset_ondelete(bind) -> str | None:
    for fk in sa.inspect(bind).get_foreign_keys("training_runs"):
        if fk.get("constrained_columns") == ["dataset_id"]:
            return (fk.get("options", {}).get("ondelete") or "").upper() or None
    return None


def _rebuild_with_dataset_ondelete(ondelete: str) -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    if _current_dataset_ondelete(bind) == ondelete:
        return  # already in the desired state (idempotent)

    constraint_name = "fk_training_runs_dataset_id"
    op.execute("ALTER TABLE training_runs RENAME TO training_runs_old")
    op.create_table(
        "training_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("model_id", sa.String(36), nullable=False),
        sa.Column("dataset_id", sa.String(36), nullable=True),
        sa.Column("output_model_version_id", sa.String(36), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="REGISTERED"),
        sa.Column("configuration", sa.JSON(), nullable=True),
        sa.Column("metrics_summary", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["model_id"], ["model_metadata.id"], name="fk_training_runs_model_id", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dataset_id"], ["training_datasets.id"], name=constraint_name, ondelete=ondelete),
        sa.ForeignKeyConstraint(["output_model_version_id"], ["model_versions.id"], name="fk_training_runs_output_model_version_id", ondelete="SET NULL"),
    )
    op.execute(
        """
        INSERT INTO training_runs (
            id, model_id, dataset_id, output_model_version_id, started_at,
            completed_at, status, configuration, metrics_summary, created_at
        )
        SELECT
            id, model_id, dataset_id, output_model_version_id, started_at,
            completed_at, status, configuration, metrics_summary, created_at
        FROM training_runs_old
        """
    )
    op.execute("DROP TABLE training_runs_old")


def upgrade() -> None:
    _rebuild_with_dataset_ondelete("SET NULL")


def downgrade() -> None:
    _rebuild_with_dataset_ondelete("RESTRICT")
