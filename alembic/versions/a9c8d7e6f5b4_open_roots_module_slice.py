"""open roots module slice: external refs, event outbox, sync ledger, WO provenance

Revision ID: a9c8d7e6f5b4
Revises: f1c8b2d3e4a5
Create Date: 2026-07-19 12:00:00.000000

First vertical slice of the Open Roots module integration. Fully additive:
four new tables (external_references, event_outbox, sync_mutations,
work_order_transitions) and provenance/sync columns on work_orders with server
defaults so existing rows need no backfill.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "a9c8d7e6f5b4"
down_revision = "f1c8b2d3e4a5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "external_references",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("resource_type", sa.String(length=40), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("local_entity_type", sa.String(length=40), nullable=False),
        sa.Column("local_entity_id", sa.Integer(), nullable=True),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "resource_type", "external_id",
                            name="uq_external_ref_provider_type_id"),
    )
    op.create_index(op.f("ix_external_references_provider"), "external_references", ["provider"])
    op.create_index(op.f("ix_external_references_resource_type"), "external_references", ["resource_type"])
    op.create_index(op.f("ix_external_references_external_id"), "external_references", ["external_id"])
    op.create_index(op.f("ix_external_references_local_entity_id"), "external_references", ["local_entity_id"])
    op.create_index(op.f("ix_external_references_organization_id"), "external_references", ["organization_id"])

    op.create_table(
        "event_outbox",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("event_version", sa.String(length=8), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("causation_id", sa.String(length=64), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_event_outbox_event_id"), "event_outbox", ["event_id"], unique=True)
    op.create_index(op.f("ix_event_outbox_event_type"), "event_outbox", ["event_type"])
    op.create_index(op.f("ix_event_outbox_organization_id"), "event_outbox", ["organization_id"])
    op.create_index(op.f("ix_event_outbox_correlation_id"), "event_outbox", ["correlation_id"])
    op.create_index(op.f("ix_event_outbox_status"), "event_outbox", ["status"])
    op.create_index("ix_event_outbox_status_next_attempt", "event_outbox", ["status", "next_attempt_at"])

    op.create_table(
        "sync_mutations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("mutation_id", sa.String(length=64), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=True),
        sa.Column("entity_type", sa.String(length=40), nullable=False),
        sa.Column("operation", sa.String(length=40), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column("client_timestamp", sa.DateTime(), nullable=True),
        sa.Column("organization_id", sa.Integer(), nullable=True),
        sa.Column("work_order_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sync_mutations_mutation_id"), "sync_mutations", ["mutation_id"], unique=True)
    op.create_index(op.f("ix_sync_mutations_device_id"), "sync_mutations", ["device_id"])
    op.create_index(op.f("ix_sync_mutations_organization_id"), "sync_mutations", ["organization_id"])
    op.create_index(op.f("ix_sync_mutations_work_order_id"), "sync_mutations", ["work_order_id"])
    op.create_index(op.f("ix_sync_mutations_status"), "sync_mutations", ["status"])

    op.create_table(
        "work_order_transitions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("work_order_id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=False),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("actor", sa.String(length=128), nullable=True),
        sa.Column("actor_type", sa.String(length=24), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("device_id", sa.String(length=64), nullable=True),
        sa.Column("gps_latitude", sa.Float(), nullable=True),
        sa.Column("gps_longitude", sa.Float(), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=24), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_work_order_transitions_work_order_id"), "work_order_transitions", ["work_order_id"])
    op.create_index(op.f("ix_work_order_transitions_organization_id"), "work_order_transitions", ["organization_id"])
    op.create_index(op.f("ix_work_order_transitions_to_status"), "work_order_transitions", ["to_status"])

    # Work-order provenance + sync columns. Server defaults backfill existing rows.
    op.add_column("work_orders", sa.Column("source", sa.String(length=24), nullable=False,
                                           server_default="local"))
    op.add_column("work_orders", sa.Column("source_module", sa.String(length=64), nullable=True))
    op.add_column("work_orders", sa.Column("source_resource_type", sa.String(length=64), nullable=True))
    op.add_column("work_orders", sa.Column("source_resource_id", sa.String(length=64), nullable=True))
    op.add_column("work_orders", sa.Column("external_workflow_id", sa.String(length=64), nullable=True))
    op.add_column("work_orders", sa.Column("sync_version", sa.Integer(), nullable=False,
                                           server_default="1"))
    op.add_column("work_orders", sa.Column("started_at", sa.DateTime(), nullable=True))
    op.add_column("work_orders", sa.Column("completed_at", sa.DateTime(), nullable=True))
    op.add_column("work_orders", sa.Column("cancelled_at", sa.DateTime(), nullable=True))
    op.create_index(op.f("ix_work_orders_source_resource_id"), "work_orders", ["source_resource_id"])
    op.create_index(op.f("ix_work_orders_external_workflow_id"), "work_orders", ["external_workflow_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_work_orders_external_workflow_id"), table_name="work_orders")
    op.drop_index(op.f("ix_work_orders_source_resource_id"), table_name="work_orders")
    for col in ("cancelled_at", "completed_at", "started_at", "sync_version",
                "external_workflow_id", "source_resource_id", "source_resource_type",
                "source_module", "source"):
        op.drop_column("work_orders", col)
    op.drop_table("work_order_transitions")
    op.drop_table("sync_mutations")
    op.drop_table("event_outbox")
    op.drop_table("external_references")
