"""Alembic migration: durable consumer idempotency + tenant access indexes."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260803_0006"
down_revision: str | None = "20260803_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "consumer_processed_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("consumer_name", sa.String(length=128), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("aggregate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=128), nullable=False),
        sa.Column("effect_key", sa.String(length=255), nullable=False),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "consumer_name",
            "event_id",
            name="uq_consumer_processed_events_name_event",
        ),
    )
    op.create_index(
        "ix_consumer_processed_events_aggregate_id",
        "consumer_processed_events",
        ["aggregate_id"],
    )
    op.create_index(
        "ix_consumer_processed_events_consumer_name",
        "consumer_processed_events",
        ["consumer_name"],
    )
    op.create_index(
        "ix_idempotency_keys_actor_id",
        "idempotency_keys",
        ["actor_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_idempotency_keys_actor_id", table_name="idempotency_keys")
    op.drop_index(
        "ix_consumer_processed_events_consumer_name",
        table_name="consumer_processed_events",
    )
    op.drop_index(
        "ix_consumer_processed_events_aggregate_id",
        table_name="consumer_processed_events",
    )
    op.drop_table("consumer_processed_events")
