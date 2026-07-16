"""add rate_limit_events (DB-backed throttle/rate-limit; serverless-safe)

Revision ID: f1c8b2d3e4a5
Revises: e7a9c4d5f6b8
Create Date: 2026-07-16 15:00:00.000000

Phase 2 of PRODUCTION_MES_PLAN.md. Replaces the in-process login throttle with
a shared table so lockouts/limits hold across Vercel instances. Not tenant
scoped (buckets are keyed by IP / token before any tenant is known).
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "f1c8b2d3e4a5"
down_revision = "e7a9c4d5f6b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rate_limit_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("bucket", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_rate_limit_events_bucket"), "rate_limit_events", ["bucket"], unique=False)
    op.create_index(op.f("ix_rate_limit_events_created_at"), "rate_limit_events", ["created_at"], unique=False)
    # Composite index matches the hot query (WHERE bucket = ? AND created_at >= ?).
    op.create_index(
        "ix_rate_limit_events_bucket_created_at",
        "rate_limit_events",
        ["bucket", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_rate_limit_events_bucket_created_at", table_name="rate_limit_events")
    op.drop_index(op.f("ix_rate_limit_events_created_at"), table_name="rate_limit_events")
    op.drop_index(op.f("ix_rate_limit_events_bucket"), table_name="rate_limit_events")
    op.drop_table("rate_limit_events")
