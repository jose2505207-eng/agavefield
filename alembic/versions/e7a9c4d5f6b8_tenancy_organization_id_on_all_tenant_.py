"""tenancy: organization_id on all tenant tables (NOT NULL, backfilled)

Revision ID: e7a9c4d5f6b8
Revises: c5d1e2f3a4b6
Create Date: 2026-07-16 12:00:00.000000

Phase 1 of PRODUCTION_MES_PLAN.md: every tenant-owned table carries a
NOT NULL, indexed ``organization_id`` (plain Integer, app-enforced — same
SQLite-safe pattern as ``work_orders.organization_id``).

Backfill policy (safe + loud):
- Rows with NULL organization_id are assigned to a single target org.
- Target resolution: ``TENANCY_BACKFILL_ORG_ID`` env var if set (validated);
  else the only existing organization; else (zero orgs AND rows needing
  backfill) a "Default Organization" is created.
- If MULTIPLE organizations exist and any row needs backfill, the migration
  FAILS LOUDLY — a human must set TENANCY_BACKFILL_ORG_ID to disambiguate.

``audit_logs.organization_id`` stays nullable (system-level events carry no
org); ``audit_logs.changed_by_user_id`` adds per-user attribution.
"""
from __future__ import annotations

import os

from alembic import op
import sqlalchemy as sa


revision = "e7a9c4d5f6b8"
down_revision = "c5d1e2f3a4b6"
branch_labels = None
depends_on = None


# Tables receiving a NEW NOT NULL organization_id (work_orders already has the
# column and only needs the NOT NULL alter; audit_logs is handled separately).
TENANT_TABLES = (
    # ops / traceability layer
    "assignees",
    "products",
    "activities",
    "seasons",
    "work_order_items",
    "execution_records",
    "photo_evidence",
    "ops_weather_snapshots",
    "reviews",
    "timeline_events",
    # shared agronomy foundation
    "farms",
    "lots",
    "field_zones",
    "agave_passports",
    # observation / intake layer
    "users",
    "field_observations",
    "model_outputs",
    "weather_snapshots",
    "escalations",
    "tasks",
    "alerts",
    "human_validations",
    "weekly_reports",
)


def _rows_needing_backfill(conn, tables: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for t in tables:
        n = conn.execute(
            sa.text(f"SELECT COUNT(*) FROM {t} WHERE organization_id IS NULL")
        ).scalar()
        if n:
            counts[t] = n
    return counts


def _resolve_target_org(conn, needs_backfill: bool) -> int | None:
    env_val = os.environ.get("TENANCY_BACKFILL_ORG_ID", "").strip()
    org_ids = [
        r[0]
        for r in conn.execute(
            sa.text("SELECT id FROM organizations ORDER BY id ASC")
        ).fetchall()
    ]
    if env_val:
        target = int(env_val)
        if target not in org_ids:
            raise RuntimeError(
                f"TENANCY_BACKFILL_ORG_ID={target} does not match any organizations.id"
            )
        return target
    if not needs_backfill:
        return None
    if len(org_ids) == 1:
        return org_ids[0]
    if len(org_ids) == 0:
        conn.execute(
            sa.text(
                "INSERT INTO organizations (name, slug, description, is_active, created_at, updated_at) "
                "VALUES ('Default Organization', 'default', "
                "'Auto-created by tenancy migration e7a9c4d5f6b8 to own pre-multi-tenant rows', "
                "1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        return conn.execute(
            sa.text("SELECT id FROM organizations WHERE slug = 'default'")
        ).scalar()
    raise RuntimeError(
        "Tenancy backfill is AMBIGUOUS: multiple organizations exist "
        f"(ids={org_ids}) and rows with NULL organization_id remain. "
        "Set TENANCY_BACKFILL_ORG_ID=<org id> to designate the owner of "
        "legacy rows, then re-run `alembic upgrade head`."
    )


def upgrade() -> None:
    conn = op.get_bind()

    # 1) Add the column nullable everywhere it is missing.
    for t in TENANT_TABLES:
        op.add_column(t, sa.Column("organization_id", sa.Integer(), nullable=True))

    # 2) Backfill NULLs (including legacy work_orders rows) to one target org.
    all_tables = list(TENANT_TABLES) + ["work_orders"]
    counts = _rows_needing_backfill(conn, all_tables)
    target = _resolve_target_org(conn, needs_backfill=bool(counts))
    if counts:
        for t, n in sorted(counts.items()):
            conn.execute(
                sa.text(
                    f"UPDATE {t} SET organization_id = :org WHERE organization_id IS NULL"
                ),
                {"org": target},
            )
            print(f"  tenancy backfill: {t}: {n} row(s) -> organization {target}")

    # 3) NOT NULL + index. batch_alter_table = table rebuild on SQLite,
    #    plain ALTER on PostgreSQL.
    for t in TENANT_TABLES:
        with op.batch_alter_table(t) as batch:
            batch.alter_column(
                "organization_id", existing_type=sa.Integer(), nullable=False
            )
        op.create_index(
            op.f(f"ix_{t}_organization_id"), t, ["organization_id"], unique=False
        )
    with op.batch_alter_table("work_orders") as batch:
        batch.alter_column(
            "organization_id", existing_type=sa.Integer(), nullable=False
        )

    # 4) Audit attribution: nullable org + acting user id.
    op.add_column("audit_logs", sa.Column("organization_id", sa.Integer(), nullable=True))
    op.create_index(
        op.f("ix_audit_logs_organization_id"), "audit_logs", ["organization_id"], unique=False
    )
    op.add_column("audit_logs", sa.Column("changed_by_user_id", sa.Integer(), nullable=True))
    op.create_index(
        op.f("ix_audit_logs_changed_by_user_id"), "audit_logs", ["changed_by_user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_audit_logs_changed_by_user_id"), table_name="audit_logs")
    op.drop_index(op.f("ix_audit_logs_organization_id"), table_name="audit_logs")
    with op.batch_alter_table("audit_logs") as batch:
        batch.drop_column("changed_by_user_id")
        batch.drop_column("organization_id")
    with op.batch_alter_table("work_orders") as batch:
        batch.alter_column("organization_id", existing_type=sa.Integer(), nullable=True)
    for t in reversed(TENANT_TABLES):
        op.drop_index(op.f(f"ix_{t}_organization_id"), table_name=t)
        with op.batch_alter_table(t) as batch:
            batch.drop_column("organization_id")
