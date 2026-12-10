"""Persist campaign scheduling and identify analytics observations.

Revision ID: k7e9a1b3c5d7
Revises: j6d8f0b2c4e6
"""

import sqlalchemy as sa
from alembic import op

revision = "k7e9a1b3c5d7"
down_revision = "j6d8f0b2c4e6"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ad_copies", sa.Column("language", sa.String(32)))
    op.add_column("campaigns", sa.Column("post_schedule", sa.DateTime()))
    op.add_column("campaigns", sa.Column("click_url", sa.String(2048)))
    op.add_column("social_posts", sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("social_posts", sa.Column("tracking_destination", sa.String(2048)))
    op.create_table(
        "pipeline_run_results",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("campaign_id", sa.String(36), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
    )
    op.create_index("ix_pipeline_run_results_campaign_id", "pipeline_run_results", ["campaign_id"])
    op.create_table(
        "creative_approvals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("platform", sa.String(100), nullable=False),
        sa.Column("poster_id", sa.String(36), sa.ForeignKey("posters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ad_copy_id", sa.String(36), sa.ForeignKey("ad_copies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("platform", "poster_id", "ad_copy_id", name="uq_creative_approval"),
    )
    with op.batch_alter_table("analytics_events") as batch:
        batch.add_column(sa.Column("event_key", sa.String(64)))
        batch.add_column(sa.Column("provider_snapshot", sa.JSON()))
        batch.add_column(sa.Column("reward_consumed_at", sa.DateTime()))
        batch.create_unique_constraint("uq_analytics_events_event_key", ["event_key"])
    op.execute(sa.text(
        "UPDATE analytics_events SET reward_consumed_at = CURRENT_TIMESTAMP "
        "WHERE EXISTS (SELECT 1 FROM optimization_results "
        "WHERE optimization_results.bandit_updated "
        "AND optimization_results.analytics_reference = 'analytics_event:' || analytics_events.id)"
    ))


def downgrade():
    op.drop_index("ix_pipeline_run_results_campaign_id", table_name="pipeline_run_results")
    op.drop_table("pipeline_run_results")
    with op.batch_alter_table("analytics_events") as batch:
        batch.drop_constraint("uq_analytics_events_event_key", type_="unique")
        batch.drop_column("reward_consumed_at")
        batch.drop_column("provider_snapshot")
        batch.drop_column("event_key")
    op.drop_column("campaigns", "post_schedule")
    op.drop_column("campaigns", "click_url")
    op.drop_table("creative_approvals")
    op.drop_column("social_posts", "requires_approval")
    op.drop_column("social_posts", "tracking_destination")
    op.drop_column("ad_copies", "language")
