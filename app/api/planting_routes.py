"""Planting (crop-cycle) API routes.

Tenant-scoped: ``organization_id`` is always resolved server-side from the
authenticated context, never trusted from the client. List reads apply the
member's data scope on top of the mandatory org filter (the same pattern as
work orders — deliberately NOT the under-scoped /lots route).
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.rbac import require_ctx_permission, tenant_context
from app.db import get_db
from app.models.crop_schemas import PlantingCreate, PlantingRead, PlantingUpdate
from app.services import planting_service, rbac_service
from app.services.planting_service import PlantingError
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api/plantings", tags=["plantings"])

# Managing plantings is a planning/catalog action.
_manage = Depends(require_ctx_permission("can_manage_catalogs"))


def _scope_filter(ctx: TenantContext, rows: list) -> list:
    """Apply the member's data scope by the planting's lot/farm, on top of org.

    Reuses the work-order scope machinery (ranch = farm_id, lot = lot_id) so
    plantings honour the same self/team/ranch/organization visibility. Machine
    and full-scope callers see everything in the org.
    """
    member = ctx.member
    if member is None or ctx.is_demo:
        return rows
    scope = getattr(member, "data_scope", "organization")
    if scope in ("organization", None):
        return rows
    ranch_ids = set(getattr(member, "scope_ranch_ids", None) or [])
    lot_ids = set(getattr(member, "scope_lot_ids", None) or [])
    if scope == "ranch" and ranch_ids:
        return [p for p in rows if p.farm_id in ranch_ids]
    if scope in ("team", "self") and (lot_ids or ranch_ids):
        return [p for p in rows
                if (p.lot_id in lot_ids) or (p.farm_id in ranch_ids)]
    return rows


@router.get("", response_model=list[PlantingRead])
def list_plantings(lot_id: Optional[int] = None, include_closed: bool = True,
                   limit: int = Query(200, le=500), db: Session = Depends(get_db),
                   ctx: TenantContext = Depends(tenant_context)):
    rows = planting_service.list_plantings(
        db, organization_id=ctx.organization_id, include_closed=include_closed,
        lot_id=lot_id,
    )
    return _scope_filter(ctx, rows)[:limit]


@router.post("", response_model=PlantingRead, status_code=201)
def create_planting(payload: PlantingCreate, db: Session = Depends(get_db),
                    ctx: TenantContext = _manage):
    try:
        planting = planting_service.create_planting(
            db, payload.model_dump(exclude_none=True), organization_id=ctx.organization_id,
            actor=ctx.username, actor_user_id=ctx.user_id,
        )
    except PlantingError as exc:
        raise HTTPException(400, str(exc))
    db.commit()
    db.refresh(planting)
    return planting_service.get_planting(db, planting.id, organization_id=ctx.organization_id)


@router.get("/{planting_id}", response_model=PlantingRead)
def get_planting(planting_id: int, db: Session = Depends(get_db),
                 ctx: TenantContext = Depends(tenant_context)):
    planting = planting_service.get_planting(db, planting_id, organization_id=ctx.organization_id)
    if planting is None:
        raise HTTPException(404, "Planting not found")
    return planting


@router.patch("/{planting_id}", response_model=PlantingRead)
def update_planting(planting_id: int, payload: PlantingUpdate, db: Session = Depends(get_db),
                    ctx: TenantContext = _manage):
    try:
        planting = planting_service.update_planting(
            db, planting_id, payload.model_dump(exclude_none=True),
            organization_id=ctx.organization_id, actor=ctx.username, actor_user_id=ctx.user_id,
        )
    except PlantingError as exc:
        raise HTTPException(400, str(exc))
    if planting is None:
        raise HTTPException(404, "Planting not found")
    db.commit()
    return planting_service.get_planting(db, planting_id, organization_id=ctx.organization_id)
