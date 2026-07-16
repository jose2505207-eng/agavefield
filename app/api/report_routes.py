"""Weekly report API routes (on-demand)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.rbac import tenant_context
from app.db import get_db
from app.services import report_service
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("/weekly")
def get_weekly(
    scope_type: str = Query("all"),
    scope_id: Optional[int] = None,
    regenerate: bool = False,
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(tenant_context),
):
    """Return the latest stored report, or generate one on demand."""
    if not regenerate:
        existing = report_service.latest_report(
            db, scope_type, scope_id, organization_id=ctx.organization_id
        )
        if existing:
            return existing
    return report_service.generate_weekly_report(
        db, organization_id=ctx.organization_id, scope_type=scope_type, scope_id=scope_id
    )


@router.post("/weekly/generate")
def generate_weekly(
    scope_type: str = Query("all"),
    scope_id: Optional[int] = None,
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(tenant_context),
):
    report = report_service.generate_weekly_report(
        db,
        organization_id=ctx.organization_id,
        scope_type=scope_type,
        scope_id=scope_id,
        persist=True,
    )
    db.commit()
    return report
