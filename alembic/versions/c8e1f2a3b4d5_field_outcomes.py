"""field outcomes & learning: work_order_outcome_specs, outcome_observations

Revision ID: c8e1f2a3b4d5
Revises: b7d4e9f10a23
Create Date: 2026-07-20 15:00:00.000000

Fully additive: two new tables. No legacy table/column is touched. Portable
across PostgreSQL and SQLite.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "c8e1f2a3b4d5"
down_revision = "b7d4e9f10a23"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "work_order_outcome_specs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_order_id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("metric", sa.String(length=120), nullable=False),
        sa.Column("unit", sa.String(length=40), nullable=True),
        sa.Column("measurement_method", sa.Text(), nullable=True),
        sa.Column("baseline_value", sa.Float(), nullable=True),
        sa.Column("baseline_captured_at", sa.DateTime(), nullable=True),
        sa.Column("expected_value", sa.Float(), nullable=True),
        sa.Column("acceptable_min", sa.Float(), nullable=True),
        sa.Column("acceptable_max", sa.Float(), nullable=True),
        sa.Column("follow_up_date", sa.DateTime(), nullable=True),
        sa.Column("responsible_person", sa.String(length=128), nullable=True),
        sa.Column("responsible_assignee_id", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["work_order_id"], ["work_orders.id"]),
        sa.ForeignKeyConstraint(["responsible_assignee_id"], ["assignees.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_work_order_outcome_specs_work_order_id"),
                    "work_order_outcome_specs", ["work_order_id"], unique=True)
    op.create_index(op.f("ix_work_order_outcome_specs_organization_id"),
                    "work_order_outcome_specs", ["organization_id"])

    op.create_table(
        "outcome_observations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("outcome_spec_id", sa.Integer(), nullable=False),
        sa.Column("work_order_id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="scheduled"),
        sa.Column("due_date", sa.DateTime(), nullable=True),
        sa.Column("metric", sa.String(length=120), nullable=False),
        sa.Column("unit", sa.String(length=40), nullable=True),
        sa.Column("baseline_value", sa.Float(), nullable=True),
        sa.Column("expected_value", sa.Float(), nullable=True),
        sa.Column("acceptable_min", sa.Float(), nullable=True),
        sa.Column("acceptable_max", sa.Float(), nullable=True),
        sa.Column("responsible_person", sa.String(length=128), nullable=True),
        sa.Column("measured_value", sa.Float(), nullable=True),
        sa.Column("measured_unit", sa.String(length=40), nullable=True),
        sa.Column("measured_at", sa.DateTime(), nullable=True),
        sa.Column("recorded_by", sa.String(length=128), nullable=True),
        sa.Column("delta_vs_baseline", sa.Float(), nullable=True),
        sa.Column("result", sa.String(length=16), nullable=True),
        sa.Column("gps_latitude", sa.Float(), nullable=True),
        sa.Column("gps_longitude", sa.Float(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["outcome_spec_id"], ["work_order_outcome_specs.id"]),
        sa.ForeignKeyConstraint(["work_order_id"], ["work_orders.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_outcome_observations_outcome_spec_id"),
                    "outcome_observations", ["outcome_spec_id"])
    op.create_index(op.f("ix_outcome_observations_work_order_id"),
                    "outcome_observations", ["work_order_id"])
    op.create_index(op.f("ix_outcome_observations_organization_id"),
                    "outcome_observations", ["organization_id"])
    op.create_index(op.f("ix_outcome_observations_status"), "outcome_observations", ["status"])
    op.create_index(op.f("ix_outcome_observations_due_date"), "outcome_observations", ["due_date"])


def downgrade() -> None:
    op.drop_table("outcome_observations")
    op.drop_table("work_order_outcome_specs")
