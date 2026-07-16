"""Alert API routes (tenant-scoped: org always comes from ctx)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.rbac import tenant_context
from app.db import get_db
from app.models.database import AgavePassport, Alert, FieldObservation
from app.models.schemas import AlertRead, EscalateRequest
from app.services import notification_service
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


@router.get("", response_model=list[AlertRead])
def list_alerts(
    severity: Optional[str] = None,
    unread_only: bool = False,
    limit: int = Query(100, le=300),
    ctx: TenantContext = Depends(tenant_context),
    db: Session = Depends(get_db),
):
    stmt = select(Alert).where(Alert.organization_id == ctx.organization_id)
    if severity:
        stmt = stmt.where(Alert.severity == severity)
    if unread_only:
        stmt = stmt.where(Alert.read.is_(False))
    stmt = stmt.order_by(Alert.created_at.desc()).limit(limit)
    return list(db.execute(stmt).scalars().all())


@router.post("/escalate", response_model=AlertRead, status_code=201)
def escalate(
    payload: EscalateRequest,
    ctx: TenantContext = Depends(tenant_context),
    db: Session = Depends(get_db),
):
    """Manual escalation: raise an alert on demand (human-requested)."""
    obs = None
    if payload.observation_id:
        obs = db.get(FieldObservation, payload.observation_id)
        if not obs or obs.organization_id != ctx.organization_id:
            # Cross-org (or missing) ids must look nonexistent.
            raise HTTPException(404, "Observation not found")
    passport_id = payload.passport_id or (obs.passport_id if obs else None)
    if payload.passport_id:
        passport = db.get(AgavePassport, payload.passport_id)
        if not passport or passport.organization_id != ctx.organization_id:
            raise HTTPException(404, "Passport not found")
    title = payload.title or "Manual escalation"
    message = payload.message or (obs.ai_summary if obs else "Manual escalation requested.")
    alert = notification_service.create_alert(
        db,
        organization_id=ctx.organization_id,
        title=title,
        message=message or "Manual escalation requested.",
        severity=payload.severity,
        reason="Manual escalation",
        channel=payload.channel,
        recipient=payload.recipient,
        passport_id=passport_id,
        observation_id=payload.observation_id,
    )
    db.commit()
    db.refresh(alert)
    return alert


@router.patch("/{alert_id}/read", response_model=AlertRead)
def mark_read(
    alert_id: int,
    ctx: TenantContext = Depends(tenant_context),
    db: Session = Depends(get_db),
):
    alert = db.get(Alert, alert_id)
    if not alert or alert.organization_id != ctx.organization_id:
        raise HTTPException(404, "Alert not found")
    alert.read = True
    db.commit()
    db.refresh(alert)
    return alert
