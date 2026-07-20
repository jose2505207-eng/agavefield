"""Crop definitions + varieties.

Crop definitions are shared identity (not tenant data): every org draws from the
same crop catalog, but each org's *plantings* are tenant-scoped
(``planting_service``). History-safe: a crop/variety referenced by a planting is
deactivated, never hard-deleted. Every mutation is audit-logged.
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.crops import CropDefinition, CropVariety, Planting
from app.services import audit_service

logger = logging.getLogger("agave.crops")


class CropError(Exception):
    """Domain error (duplicate code, cross-crop variety, ...)."""


# --------------------------------------------------------------------------- #
# Crop definitions
# --------------------------------------------------------------------------- #
def list_crops(db: Session, *, include_inactive: bool = True) -> list[CropDefinition]:
    stmt = select(CropDefinition)
    if not include_inactive:
        stmt = stmt.where(CropDefinition.active.is_(True))
    return list(db.execute(stmt.order_by(CropDefinition.common_name)).scalars().all())


def get_crop(db: Session, crop_id: int) -> Optional[CropDefinition]:
    return db.get(CropDefinition, crop_id)


def get_crop_by_code(db: Session, code: str) -> Optional[CropDefinition]:
    return db.execute(
        select(CropDefinition).where(CropDefinition.code == code.strip().lower())
    ).scalars().first()


def create_crop(db: Session, data: dict, *, actor: Optional[str] = None,
                actor_user_id: Optional[int] = None) -> CropDefinition:
    code = str(data.get("code", "")).strip().lower()
    if not code:
        raise CropError("Crop code is required")
    if get_crop_by_code(db, code) is not None:
        raise CropError(f"Crop code '{code}' already exists")
    crop = CropDefinition(
        code=code,
        common_name=data["common_name"],
        scientific_name=data.get("scientific_name"),
        description=data.get("description"),
        default_tracking_level=data.get("default_tracking_level", "lot"),
        created_by=actor or data.get("created_by"),
    )
    db.add(crop)
    db.flush()
    audit_service.log(db, entity_type="crop_definition", entity_id=crop.id, action="create",
                      new_values={"code": code, "common_name": crop.common_name},
                      changed_by=actor, changed_by_user_id=actor_user_id)
    return crop


def update_crop(db: Session, crop_id: int, data: dict, *, actor: Optional[str] = None,
                actor_user_id: Optional[int] = None) -> Optional[CropDefinition]:
    crop = db.get(CropDefinition, crop_id)
    if crop is None:
        return None
    old = {k: getattr(crop, k) for k in data if hasattr(crop, k)}
    for k, v in data.items():
        if k == "code":  # the stable slug is immutable once created
            continue
        if v is not None and hasattr(crop, k):
            setattr(crop, k, v)
    db.flush()
    action = "deactivate" if data.get("active") is False else "update"
    audit_service.log(db, entity_type="crop_definition", entity_id=crop.id, action=action,
                      old_values=old, new_values=data,
                      changed_by=actor, changed_by_user_id=actor_user_id)
    return crop


# --------------------------------------------------------------------------- #
# Crop varieties
# --------------------------------------------------------------------------- #
def list_varieties(db: Session, crop_id: int, *, include_inactive: bool = True
                   ) -> list[CropVariety]:
    stmt = select(CropVariety).where(CropVariety.crop_id == crop_id)
    if not include_inactive:
        stmt = stmt.where(CropVariety.active.is_(True))
    return list(db.execute(stmt.order_by(CropVariety.name)).scalars().all())


def get_variety(db: Session, variety_id: int) -> Optional[CropVariety]:
    return db.get(CropVariety, variety_id)


def create_variety(db: Session, crop_id: int, data: dict, *, actor: Optional[str] = None,
                   actor_user_id: Optional[int] = None) -> CropVariety:
    crop = db.get(CropDefinition, crop_id)
    if crop is None:
        raise CropError("Crop not found")
    code = str(data.get("code", "")).strip()
    if not code:
        raise CropError("Variety code is required")
    existing = db.execute(
        select(CropVariety).where(CropVariety.crop_id == crop_id, CropVariety.code == code)
    ).scalars().first()
    if existing is not None:
        raise CropError(f"Variety code '{code}' already exists for this crop")
    variety = CropVariety(
        crop_id=crop_id, code=code, name=data["name"],
        description=data.get("description"), metadata_json=data.get("metadata_json"),
    )
    db.add(variety)
    db.flush()
    audit_service.log(db, entity_type="crop_variety", entity_id=variety.id, action="create",
                      new_values={"crop_id": crop_id, "code": code, "name": variety.name},
                      changed_by=actor, changed_by_user_id=actor_user_id)
    return variety


def variety_belongs_to_crop(db: Session, variety_id: int, crop_id: int) -> bool:
    v = db.get(CropVariety, variety_id)
    return v is not None and v.crop_id == crop_id


def references_exist(db: Session, *, crop_id: Optional[int] = None,
                     variety_id: Optional[int] = None) -> bool:
    """Whether any planting references this crop or variety (guards hard delete)."""
    stmt = select(func.count(Planting.id))
    if crop_id is not None:
        stmt = stmt.where(Planting.crop_id == crop_id)
    if variety_id is not None:
        stmt = stmt.where(Planting.variety_id == variety_id)
    return (db.scalar(stmt) or 0) > 0
