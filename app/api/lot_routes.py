"""Lot API routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.rbac import require_ctx_permission, tenant_context
from app.db import get_db
from app.models.database import Lot
from app.models.schemas import LotCreate, LotRead, ObservationRead
from app.services import observation_service
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/lots", tags=["lots"])


def _get_org_lot(db: Session, lot_id: int, organization_id: int) -> Lot | None:
    lot = db.get(Lot, lot_id)
    if lot is None or lot.organization_id != organization_id:
        return None  # cross-org ids must look nonexistent
    return lot


@router.get("", response_model=list[LotRead])
def list_lots(
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(tenant_context),
):
    return list(
        db.execute(
            select(Lot)
            .where(Lot.organization_id == ctx.organization_id)
            .order_by(Lot.lot_code)
        )
        .scalars()
        .all()
    )


@router.post("", response_model=LotRead, status_code=201)
def create_lot(
    payload: LotCreate,
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(require_ctx_permission("can_manage_catalogs")),
):
    lot = Lot(organization_id=ctx.organization_id, **payload.model_dump())
    db.add(lot)
    db.commit()
    db.refresh(lot)
    return lot


@router.get("/{lot_id}", response_model=LotRead)
def get_lot(
    lot_id: int,
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(tenant_context),
):
    lot = _get_org_lot(db, lot_id, ctx.organization_id)
    if not lot:
        raise HTTPException(404, "Lot not found")
    return lot


@router.get("/{lot_id}/observations", response_model=list[ObservationRead])
def lot_observations(
    lot_id: int,
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(tenant_context),
):
    if not _get_org_lot(db, lot_id, ctx.organization_id):
        raise HTTPException(404, "Lot not found")
    return observation_service.list_observations(
        db, lot_id=lot_id, limit=200, organization_id=ctx.organization_id
    )
