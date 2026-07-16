"""Product & Activity catalog API routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from app.api.rbac import require_ctx_permission, tenant_context
from app.db import get_db
from app.models.ops_schemas import (
    ActivityCreate,
    ActivityRead,
    ActivityUpdate,
    ProductCreate,
    ProductRead,
    ProductUpdate,
)
from app.services import catalog_service
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api", tags=["catalogs"])

_manage_catalogs = Depends(require_ctx_permission("can_manage_catalogs"))


# --- Products ---
@router.get("/products", response_model=list[ProductRead])
def list_products(
    include_inactive: bool = True,
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(tenant_context),
):
    return catalog_service.list_products(
        db, include_inactive=include_inactive, organization_id=ctx.organization_id
    )


@router.post("/products", response_model=ProductRead, status_code=201)
def create_product(
    payload: ProductCreate,
    db: Session = Depends(get_db),
    ctx: TenantContext = _manage_catalogs,
):
    obj = catalog_service.create_product(
        db, payload.model_dump(exclude_none=True), actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    db.commit()
    db.refresh(obj)
    return obj


@router.patch("/products/{product_id}", response_model=ProductRead)
def update_product(
    product_id: int,
    payload: ProductUpdate,
    db: Session = Depends(get_db),
    ctx: TenantContext = _manage_catalogs,
):
    obj = catalog_service.update_product(
        db, product_id, payload.model_dump(exclude_none=True), actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    if not obj:
        raise HTTPException(404, "Product not found")
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/products/{product_id}")
def delete_product(
    product_id: int,
    db: Session = Depends(get_db),
    ctx: TenantContext = _manage_catalogs,
):
    result = catalog_service.delete_or_deactivate_product(
        db, product_id, actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    if result == "not_found":
        raise HTTPException(404, "Product not found")
    db.commit()
    return {"result": result}


# --- Activities ---
@router.get("/activities", response_model=list[ActivityRead])
def list_activities(
    include_inactive: bool = True,
    db: Session = Depends(get_db),
    ctx: TenantContext = Depends(tenant_context),
):
    return catalog_service.list_activities(
        db, include_inactive=include_inactive, organization_id=ctx.organization_id
    )


@router.post("/activities", response_model=ActivityRead, status_code=201)
def create_activity(
    payload: ActivityCreate,
    db: Session = Depends(get_db),
    ctx: TenantContext = _manage_catalogs,
):
    obj = catalog_service.create_activity(
        db, payload.model_dump(exclude_none=True), actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    db.commit()
    db.refresh(obj)
    return obj


@router.patch("/activities/{activity_id}", response_model=ActivityRead)
def update_activity(
    activity_id: int,
    payload: ActivityUpdate,
    db: Session = Depends(get_db),
    ctx: TenantContext = _manage_catalogs,
):
    obj = catalog_service.update_activity(
        db, activity_id, payload.model_dump(exclude_none=True), actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    if not obj:
        raise HTTPException(404, "Activity not found")
    db.commit()
    db.refresh(obj)
    return obj


@router.delete("/activities/{activity_id}")
def delete_activity(
    activity_id: int,
    db: Session = Depends(get_db),
    ctx: TenantContext = _manage_catalogs,
):
    result = catalog_service.delete_or_deactivate_activity(
        db, activity_id, actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    if result == "not_found":
        raise HTTPException(404, "Activity not found")
    db.commit()
    return {"result": result}


# --- CSV import (bulk-load real catalogs; carbon factors must be your values) ---
@router.post("/catalog/import")
async def import_catalog(
    kind: str = Query(..., pattern="^(products|activities)$"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    ctx: TenantContext = _manage_catalogs,
):
    """Bulk-import products or activities from an uploaded CSV.

    Template columns: scripts/catalog_products.template.csv /
    catalog_activities.template.csv. Blank cells are skipped; no data is invented.
    """
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")  # tolerate a BOM from spreadsheet exports
    except UnicodeDecodeError:
        raise HTTPException(400, "File must be UTF-8 encoded CSV")
    if not text.strip():
        raise HTTPException(400, "Uploaded file is empty")
    summary = catalog_service.import_csv(
        db, kind, text, actor=ctx.username,
        organization_id=ctx.organization_id, actor_user_id=ctx.user_id,
    )
    db.commit()
    return summary
