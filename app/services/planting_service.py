"""Plantings (crop-cycle instances). Tenant-scoped + member-data-scope aware.

A planting binds a crop (and optional variety) to a lot/field for one cycle. A
lot may hold several plantings over time (rotation) or at once (intercropping).
History-safe: referenced plantings are closed, never hard-deleted. Every
mutation is audit-logged. ``organization_id`` is always resolved server-side by
the caller (route) from the tenant context — never trusted from the client.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.crops import (
    PLANTING_OPEN_STATUSES,
    CropDefinition,
    CropVariety,
    Planting,
)
from app.models.database import Farm, Lot
from app.models.operations import Season
from app.services import audit_service, crop_service

logger = logging.getLogger("agave.plantings")


class PlantingError(Exception):
    """Domain error (missing crop, cross-crop variety, cross-org location, ...)."""


def generate_planting_code(db: Session) -> str:
    year = datetime.utcnow().year
    count = db.scalar(
        select(func.count(Planting.id)).where(Planting.planting_code.like(f"PLT-{year}-%"))
    ) or 0
    return f"PLT-{year}-{count + 1:04d}"


def _label(db: Session, p: Planting):
    """Attach denormalized crop/variety labels for read responses."""
    crop = db.get(CropDefinition, p.crop_id) if p.crop_id else None
    variety = db.get(CropVariety, p.variety_id) if p.variety_id else None
    p.crop_code = crop.code if crop else None  # type: ignore[attr-defined]
    p.crop_common_name = crop.common_name if crop else None  # type: ignore[attr-defined]
    p.variety_code = variety.code if variety else None  # type: ignore[attr-defined]
    p.variety_name = variety.name if variety else None  # type: ignore[attr-defined]
    return p


def _validate_location_refs(db: Session, data: dict, *, organization_id: int) -> None:
    """Drop farm/lot/season ids that don't belong to the caller's org.

    Mirrors work_order_service: a planted cross-org id must behave like a
    nonexistent one, never leak or link another tenant's rows.
    """
    for key, model in (("farm_id", Farm), ("lot_id", Lot), ("season_id", Season)):
        ref_id = data.get(key)
        if ref_id is None:
            continue
        row = db.get(model, ref_id)
        if row is None or getattr(row, "organization_id", None) != organization_id:
            data[key] = None


def _validate_crop_and_variety(db: Session, *, crop_id: int, variety_id: Optional[int]) -> None:
    crop = db.get(CropDefinition, crop_id)
    if crop is None or not crop.active:
        raise PlantingError("Crop not found or inactive")
    if variety_id is not None and not crop_service.variety_belongs_to_crop(db, variety_id, crop_id):
        raise PlantingError("Variety does not belong to the selected crop")


def list_plantings(db: Session, *, organization_id: int, include_closed: bool = True,
                   lot_id: Optional[int] = None) -> list[Planting]:
    stmt = select(Planting).where(Planting.organization_id == organization_id)
    if not include_closed:
        stmt = stmt.where(Planting.status != "closed")
    if lot_id is not None:
        stmt = stmt.where(Planting.lot_id == lot_id)
    rows = list(db.execute(stmt.order_by(Planting.id.desc())).scalars().all())
    return [_label(db, p) for p in rows]


def get_planting(db: Session, planting_id: int, *, organization_id: int) -> Optional[Planting]:
    p = db.get(Planting, planting_id)
    if p is None or p.organization_id != organization_id:
        return None  # cross-org ids look nonexistent (route answers 404)
    return _label(db, p)


def create_planting(db: Session, data: dict, *, organization_id: int,
                    actor: Optional[str] = None, actor_user_id: Optional[int] = None) -> Planting:
    data = dict(data)
    data.pop("organization_id", None)  # never trust client-supplied org
    crop_id = data.get("crop_id")
    if not crop_id:
        raise PlantingError("crop_id is required")
    _validate_crop_and_variety(db, crop_id=crop_id, variety_id=data.get("variety_id"))
    _validate_location_refs(db, data, organization_id=organization_id)

    crop = db.get(CropDefinition, crop_id)
    tracking_level = data.get("tracking_level") or (crop.default_tracking_level if crop else "lot")
    code = (data.get("planting_code") or "").strip() or generate_planting_code(db)

    planting = Planting(
        planting_code=code,
        organization_id=organization_id,
        crop_id=crop_id,
        variety_id=data.get("variety_id"),
        farm_id=data.get("farm_id"),
        lot_id=data.get("lot_id"),
        season_id=data.get("season_id"),
        planted_at=data.get("planted_at"),
        status=data.get("status", "active"),
        tracking_level=tracking_level,
        estimated_age_months=data.get("estimated_age_months"),
        notes=data.get("notes"),
        metadata_json=data.get("metadata_json"),
        created_by=actor or data.get("created_by"),
    )
    db.add(planting)
    db.flush()
    audit_service.log(db, entity_type="planting", entity_id=planting.id, action="create",
                      new_values={"planting_code": code, "crop_id": crop_id,
                                  "lot_id": planting.lot_id, "status": planting.status},
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
    return _label(db, planting)


def update_planting(db: Session, planting_id: int, data: dict, *, organization_id: int,
                    actor: Optional[str] = None, actor_user_id: Optional[int] = None
                    ) -> Optional[Planting]:
    planting = db.get(Planting, planting_id)
    if planting is None or planting.organization_id != organization_id:
        return None
    data = dict(data)
    data.pop("organization_id", None)
    data.pop("planting_code", None)  # the stable code is immutable
    # Re-validate crop/variety pairing if either changes.
    new_variety = data.get("variety_id", planting.variety_id)
    if "variety_id" in data and new_variety is not None:
        if not crop_service.variety_belongs_to_crop(db, new_variety, planting.crop_id):
            raise PlantingError("Variety does not belong to this planting's crop")
    _validate_location_refs(db, data, organization_id=organization_id)
    # Closing a planting stamps ended_at if not supplied.
    if data.get("status") == "closed" and not data.get("ended_at") and planting.ended_at is None:
        data["ended_at"] = datetime.utcnow()

    old = {k: getattr(planting, k) for k in data if hasattr(planting, k)}
    for k, v in data.items():
        if v is not None and hasattr(planting, k):
            setattr(planting, k, v)
    db.flush()
    action = "close" if data.get("status") == "closed" else "update"
    audit_service.log(db, entity_type="planting", entity_id=planting.id, action=action,
                      old_values=old, new_values=data, organization_id=organization_id,
                      changed_by=actor, changed_by_user_id=actor_user_id)
    return _label(db, planting)


def resolve_for_work_order(db: Session, planting_id: int, *, organization_id: int) -> Planting:
    """Validate a planting for a work order and return it.

    Raises :class:`PlantingError` if missing/cross-org or not open (planned or
    active). The work-order service uses this to derive location fields.
    """
    planting = db.get(Planting, planting_id)
    if planting is None or planting.organization_id != organization_id:
        raise PlantingError("Planting not found")
    if planting.status not in PLANTING_OPEN_STATUSES:
        raise PlantingError(f"Planting is {planting.status}; only planned/active plantings accept work orders")
    return planting
