"""Field Outcomes & Learning API.

Two surfaces:
- The outcome SPEC on a work order (what we intend to measure) — a planning
  action, gated by ``can_create_work_orders``.
- Outcome OBSERVATIONS (the follow-up measurements) — recording a result is a
  verification action, gated by ``can_review_work_orders``; reads need only an
  authenticated tenant context.

``organization_id`` is always resolved server-side from the tenant context.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.rbac import require_ctx_permission, tenant_context
from app.db import get_db
from app.models.outcome_schemas import (
    OutcomeMeasurementRecord,
    OutcomeObservationRead,
    OutcomeSpecCreate,
    OutcomeSpecRead,
    OutcomeSpecUpdate,
)
from app.services import outcome_service
from app.services.outcome_service import OutcomeError
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api", tags=["outcomes"])

_manage_spec = Depends(require_ctx_permission("can_create_work_orders"))
_record = Depends(require_ctx_permission("can_review_work_orders"))


def _obs_read(obs) -> OutcomeObservationRead:
    d = OutcomeObservationRead.model_validate(obs)
    d.is_overdue = outcome_service.is_overdue(obs)
    return d


# --------------------------------------------------------------------------- #
# Outcome spec (one per work order)
# --------------------------------------------------------------------------- #
@router.post("/work-orders/{work_order_id}/outcome-spec",
             response_model=OutcomeSpecRead, status_code=201)
def create_outcome_spec(work_order_id: int, payload: OutcomeSpecCreate,
                        db: Session = Depends(get_db), ctx: TenantContext = _manage_spec):
    try:
        spec = outcome_service.create_spec(
            db, work_order_id, payload.model_dump(exclude_none=True),
            organization_id=ctx.organization_id, actor=ctx.username, actor_user_id=ctx.user_id,
        )
    except OutcomeError as exc:
        msg = str(exc)
        raise HTTPException(404 if msg == "Work order not found" else 400, msg)
    db.commit()
    db.refresh(spec)
    return spec


@router.get("/work-orders/{work_order_id}/outcome-spec", response_model=OutcomeSpecRead)
def get_outcome_spec(work_order_id: int, db: Session = Depends(get_db),
                     ctx: TenantContext = Depends(tenant_context)):
    spec = outcome_service.get_spec(db, work_order_id, organization_id=ctx.organization_id)
    if spec is None:
        raise HTTPException(404, "No outcome spec for this work order")
    return spec


@router.patch("/work-orders/{work_order_id}/outcome-spec", response_model=OutcomeSpecRead)
def update_outcome_spec(work_order_id: int, payload: OutcomeSpecUpdate,
                        db: Session = Depends(get_db), ctx: TenantContext = _manage_spec):
    try:
        spec = outcome_service.update_spec(
            db, work_order_id, payload.model_dump(exclude_none=True),
            organization_id=ctx.organization_id, actor=ctx.username, actor_user_id=ctx.user_id,
        )
    except OutcomeError as exc:
        raise HTTPException(400, str(exc))
    if spec is None:
        raise HTTPException(404, "No outcome spec for this work order")
    db.commit()
    db.refresh(spec)
    return spec


# --------------------------------------------------------------------------- #
# Outcome observations (follow-up measurements)
# --------------------------------------------------------------------------- #
@router.get("/outcomes", response_model=list[OutcomeObservationRead])
def list_outcomes(status: Optional[str] = None, work_order_id: Optional[int] = None,
                  overdue_only: bool = False, limit: int = Query(200, le=500),
                  db: Session = Depends(get_db), ctx: TenantContext = Depends(tenant_context)):
    rows = outcome_service.list_observations(
        db, organization_id=ctx.organization_id, status=status,
        work_order_id=work_order_id, overdue_only=overdue_only, limit=limit,
    )
    return [_obs_read(o) for o in rows]


@router.get("/outcomes/overdue", response_model=list[OutcomeObservationRead])
def list_overdue_outcomes(db: Session = Depends(get_db),
                          ctx: TenantContext = Depends(tenant_context)):
    rows = outcome_service.list_observations(
        db, organization_id=ctx.organization_id, status="scheduled", overdue_only=True,
    )
    return [_obs_read(o) for o in rows]


@router.get("/outcomes/{observation_id}", response_model=OutcomeObservationRead)
def get_outcome(observation_id: int, db: Session = Depends(get_db),
                ctx: TenantContext = Depends(tenant_context)):
    obs = outcome_service.get_observation(db, observation_id, organization_id=ctx.organization_id)
    if obs is None:
        raise HTTPException(404, "Outcome observation not found")
    return _obs_read(obs)


@router.post("/outcomes/{observation_id}/record", response_model=OutcomeObservationRead)
def record_outcome(observation_id: int, payload: OutcomeMeasurementRecord,
                   db: Session = Depends(get_db), ctx: TenantContext = _record):
    try:
        obs = outcome_service.record_measurement(
            db, observation_id, payload.model_dump(exclude_none=True),
            organization_id=ctx.organization_id, actor=ctx.username, actor_user_id=ctx.user_id,
        )
    except OutcomeError as exc:
        raise HTTPException(400, str(exc))
    if obs is None:
        raise HTTPException(404, "Outcome observation not found")
    db.commit()
    db.refresh(obs)
    return _obs_read(obs)
