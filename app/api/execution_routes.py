"""Execution record reads + manual carbon override (staff only)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.rbac import require_ctx_permission, tenant_context
from app.db import get_db
from app.models.operations import ExecutionRecord
from app.models.ops_schemas import CarbonOverrideRequest, ExecutionRead
from app.services import execution_service, rbac_service
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api/executions", tags=["executions"])


@router.get("", response_model=list[ExecutionRead])
def list_executions(
    compliance_status: Optional[str] = None,
    work_order_id: Optional[int] = None,
    limit: int = Query(200, le=500),
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(tenant_context),
):
    """Field-execution board: submitted/approved/etc. records across work orders."""
    stmt = select(ExecutionRecord).where(
        ExecutionRecord.organization_id == ctx.organization_id
    )
    if compliance_status:
        stmt = stmt.where(ExecutionRecord.compliance_status == compliance_status)
    if work_order_id:
        stmt = stmt.where(ExecutionRecord.work_order_id == work_order_id)
    stmt = stmt.order_by(ExecutionRecord.id.desc()).limit(limit)
    rows = list(db.execute(stmt).scalars().all())
    # Data-scope narrowing (self/team/ranch) on top of the mandatory org filter.
    visible = rbac_service.filter_executions_by_scope(
        db, ctx.member, rows, is_demo=ctx.is_demo
    )
    return execution_service.attach_work_order_codes(db, visible)


@router.get("/{execution_id}", response_model=ExecutionRead)
def get_execution(
    execution_id: int,
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(tenant_context),
):
    er = db.get(ExecutionRecord, execution_id)
    if not er or er.organization_id != ctx.organization_id:
        raise HTTPException(404, "Execution record not found")
    return execution_service.attach_work_order_codes(db, [er])[0]


@router.post("/{execution_id}/carbon-override")
def carbon_override(
    execution_id: int,
    payload: CarbonOverrideRequest,
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(require_ctx_permission("can_review_work_orders")),
):
    result = execution_service.override_carbon(
        db,
        execution_id,
        value=payload.value,
        reason=payload.reason,
        user=payload.user or ctx.username,
        organization_id=ctx.organization_id,
        actor_user_id=ctx.user_id,
    )
    if result is None:
        raise HTTPException(404, "Execution record not found")
    db.commit()
    return result
