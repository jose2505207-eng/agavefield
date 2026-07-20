"""multi-crop foundation: crop_definitions, crop_varieties, plantings, WO.planting_id

Revision ID: b7d4e9f10a23
Revises: a9c8d7e6f5b4
Create Date: 2026-07-20 09:00:00.000000

Phase 1 of the multi-crop migration (docs/architecture/multi-crop-migration.md).
Fully ADDITIVE: three new tables plus a nullable work_orders.planting_id FK.
No legacy table or column is renamed, dropped, or backfilled here (the legacy
crop-context backfill is a separate, opt-in script). Portable across
PostgreSQL and SQLite.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "b7d4e9f10a23"
down_revision = "a9c8d7e6f5b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "crop_definitions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("common_name", sa.String(length=255), nullable=False),
        sa.Column("scientific_name", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("default_tracking_level", sa.String(length=16), nullable=False,
                  server_default="lot"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_crop_definitions_code"), "crop_definitions", ["code"], unique=True)
    op.create_index(op.f("ix_crop_definitions_active"), "crop_definitions", ["active"])

    op.create_table(
        "crop_varieties",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("crop_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["crop_id"], ["crop_definitions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("crop_id", "code", name="uq_crop_variety_crop_code"),
    )
    op.create_index(op.f("ix_crop_varieties_crop_id"), "crop_varieties", ["crop_id"])
    op.create_index(op.f("ix_crop_varieties_active"), "crop_varieties", ["active"])

    op.create_table(
        "plantings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("planting_code", sa.String(length=64), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("farm_id", sa.Integer(), nullable=True),
        sa.Column("lot_id", sa.Integer(), nullable=True),
        sa.Column("crop_id", sa.Integer(), nullable=False),
        sa.Column("variety_id", sa.Integer(), nullable=True),
        sa.Column("season_id", sa.Integer(), nullable=True),
        sa.Column("planted_at", sa.DateTime(), nullable=True),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("tracking_level", sa.String(length=16), nullable=False, server_default="lot"),
        sa.Column("estimated_age_months", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"]),
        sa.ForeignKeyConstraint(["lot_id"], ["lots.id"]),
        sa.ForeignKeyConstraint(["crop_id"], ["crop_definitions.id"]),
        sa.ForeignKeyConstraint(["variety_id"], ["crop_varieties.id"]),
        sa.ForeignKeyConstraint(["season_id"], ["seasons.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_plantings_planting_code"), "plantings", ["planting_code"], unique=True)
    op.create_index(op.f("ix_plantings_organization_id"), "plantings", ["organization_id"])
    op.create_index(op.f("ix_plantings_farm_id"), "plantings", ["farm_id"])
    op.create_index(op.f("ix_plantings_lot_id"), "plantings", ["lot_id"])
    op.create_index(op.f("ix_plantings_crop_id"), "plantings", ["crop_id"])
    op.create_index(op.f("ix_plantings_status"), "plantings", ["status"])

    # Additive nullable FK on work_orders. Existing rows get NULL and keep working.
    # batch_alter for SQLite (ALTER ADD COLUMN with FK); a plain op on PostgreSQL.
    with op.batch_alter_table("work_orders") as batch:
        batch.add_column(sa.Column("planting_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_work_orders_planting_id", "plantings", ["planting_id"], ["id"]
        )
    op.create_index(op.f("ix_work_orders_planting_id"), "work_orders", ["planting_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_work_orders_planting_id"), table_name="work_orders")
    with op.batch_alter_table("work_orders") as batch:
        batch.drop_constraint("fk_work_orders_planting_id", type_="foreignkey")
        batch.drop_column("planting_id")
    op.drop_table("plantings")
    op.drop_table("crop_varieties")
    op.drop_table("crop_definitions")
