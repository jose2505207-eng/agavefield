"""add work_order_assignees association table (multiple recipients per work order)

Revision ID: c5d1e2f3a4b6
Revises: d73fc3ae1bd8
Create Date: 2026-07-02 04:10:00.000000

Additive only, SQLite-safe. A work order can now be assigned to several people.
The legacy ``work_orders.assigned_to_id`` / ``assigned_to_email`` columns are
kept in sync with the first assignee for backward compatibility.
"""
from alembic import op
import sqlalchemy as sa


revision = "c5d1e2f3a4b6"
down_revision = "d73fc3ae1bd8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "work_order_assignees",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_order_id", sa.Integer(), nullable=False),
        sa.Column("assignee_id", sa.Integer(), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["work_order_id"], ["work_orders.id"]),
        sa.ForeignKeyConstraint(["assignee_id"], ["assignees.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_work_order_assignees_work_order_id"),
        "work_order_assignees",
        ["work_order_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_work_order_assignees_assignee_id"),
        "work_order_assignees",
        ["assignee_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_work_order_assignees_assignee_id"), table_name="work_order_assignees")
    op.drop_index(op.f("ix_work_order_assignees_work_order_id"), table_name="work_order_assignees")
    op.drop_table("work_order_assignees")
