"""Crop definition + variety API routes.

Crop definitions are shared identity (org-neutral), so reads need only an
authenticated tenant context and writes require ``can_manage_catalogs`` — the
same permission that gates the product/activity catalogs. Business logic lives
in ``crop_service``; handlers only orchestrate + translate domain errors.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.rbac import require_ctx_permission, tenant_context
from app.db import get_db
from app.models.crop_schemas import (
    CropCreate,
    CropRead,
    CropUpdate,
    VarietyCreate,
    VarietyRead,
)
from app.services import crop_service
from app.services.crop_service import CropError
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api/crops", tags=["crops"])

_manage = Depends(require_ctx_permission("can_manage_catalogs"))


@router.get("", response_model=list[CropRead])
def list_crops(include_inactive: bool = True, db: Session = Depends(get_db),
               ctx: TenantContext = Depends(tenant_context)):
    return crop_service.list_crops(db, include_inactive=include_inactive)


@router.post("", response_model=CropRead, status_code=201)
def create_crop(payload: CropCreate, db: Session = Depends(get_db), ctx: TenantContext = _manage):
    try:
        crop = crop_service.create_crop(
            db, payload.model_dump(exclude_none=True), actor=ctx.username,
            actor_user_id=ctx.user_id,
        )
    except CropError as exc:
        raise HTTPException(409, str(exc))
    db.commit()
    db.refresh(crop)
    return crop


@router.patch("/{crop_id}", response_model=CropRead)
def update_crop(crop_id: int, payload: CropUpdate, db: Session = Depends(get_db),
                ctx: TenantContext = _manage):
    crop = crop_service.update_crop(
        db, crop_id, payload.model_dump(exclude_none=True), actor=ctx.username,
        actor_user_id=ctx.user_id,
    )
    if crop is None:
        raise HTTPException(404, "Crop not found")
    db.commit()
    db.refresh(crop)
    return crop


@router.get("/{crop_id}/varieties", response_model=list[VarietyRead])
def list_varieties(crop_id: int, include_inactive: bool = True, db: Session = Depends(get_db),
                   ctx: TenantContext = Depends(tenant_context)):
    if crop_service.get_crop(db, crop_id) is None:
        raise HTTPException(404, "Crop not found")
    return crop_service.list_varieties(db, crop_id, include_inactive=include_inactive)


@router.post("/{crop_id}/varieties", response_model=VarietyRead, status_code=201)
def create_variety(crop_id: int, payload: VarietyCreate, db: Session = Depends(get_db),
                   ctx: TenantContext = _manage):
    try:
        variety = crop_service.create_variety(
            db, crop_id, payload.model_dump(exclude_none=True), actor=ctx.username,
            actor_user_id=ctx.user_id,
        )
    except CropError as exc:
        raise HTTPException(409, str(exc))
    db.commit()
    db.refresh(variety)
    return variety
