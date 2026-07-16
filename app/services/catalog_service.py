"""CRUD for the editable catalogs + assignee directory.

History-safe: records referenced by work orders / executions are never hard
deleted — they are deactivated. Every mutation is written to the audit log.

Tenancy (Phase 1): every function takes a required keyword-only
``organization_id``. Reads filter by it, inserts set it, and by-id lookups
verify it — a cross-org id behaves exactly like a nonexistent one.
"""
from __future__ import annotations

import logging
from typing import Optional, Type

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.operations import (
    Activity,
    Assignee,
    ExecutionRecord,
    Product,
    Review,
    WorkOrder,
    WorkOrderItem,
)
from app.services import audit_service

logger = logging.getLogger("agave.catalog")


def _get_scoped(db: Session, model: Type, pk: int, organization_id: int):
    """Fetch by pk, then verify tenant ownership (mismatch → None → 404)."""
    obj = db.get(model, pk)
    if obj is None or obj.organization_id != organization_id:
        return None
    return obj


def _create(db: Session, model: Type, data: dict, entity_type: str,
            organization_id: int, actor: Optional[str], actor_user_id: Optional[int]):
    payload = {k: v for k, v in data.items() if v is not None}
    payload.pop("organization_id", None)  # never trust client-supplied org
    obj = model(**payload, organization_id=organization_id)
    db.add(obj)
    db.flush()
    audit_service.log(db, entity_type=entity_type, entity_id=obj.id, action="create",
                      new_values=data, organization_id=organization_id,
                      changed_by=actor or data.get("created_by"),
                      changed_by_user_id=actor_user_id)
    return obj


def _update(db: Session, obj, data: dict, entity_type: str,
            organization_id: int, actor: Optional[str], actor_user_id: Optional[int]):
    old = {k: getattr(obj, k) for k in data if hasattr(obj, k)}
    for k, v in data.items():
        if k == "organization_id":
            continue  # tenant ownership is immutable
        if v is not None and hasattr(obj, k):
            setattr(obj, k, v)
    db.flush()
    audit_service.log(db, entity_type=entity_type, entity_id=obj.id, action="update",
                      old_values=old, new_values=data, organization_id=organization_id,
                      changed_by=actor, changed_by_user_id=actor_user_id)
    return obj


def _references_exist(db: Session, *conditions_counts: int) -> bool:
    return any(c and c > 0 for c in conditions_counts)


# --------------------------------------------------------------------------- #
# CSV import (real data only — never invents carbon factors; blanks are skipped)
# --------------------------------------------------------------------------- #
_CSV_FLOAT = {"carbon_factor_value", "default_dose_value", "min_dose_value", "max_dose_value"}
_CSV_BOOL = {"allowed", "restricted", "prohibited", "active", "requires_product",
             "requires_photo_evidence", "requires_geolocation", "requires_surface_area",
             "requires_dose", "requires_weather_snapshot"}
_CSV_INT = {"default_required_photo_count", "default_follow_up_days"}


def _coerce_csv_row(row: dict) -> dict:
    """Type-coerce a CSV row; skip blank cells so partial rows are allowed."""
    out: dict = {}
    for k, v in row.items():
        if k is None or v is None or str(v).strip() == "":
            continue
        key = k.strip()
        val = str(v).strip()
        try:
            if key in _CSV_FLOAT:
                out[key] = float(val)
            elif key in _CSV_INT:
                out[key] = int(val)
            elif key in _CSV_BOOL:
                out[key] = val.lower() in ("1", "true", "yes", "y")
            else:
                out[key] = val
        except ValueError:
            # Leave malformed numerics out rather than guess a value.
            continue
    return out


def import_csv(db: Session, kind: str, csv_text: str, actor: Optional[str] = None,
               *, organization_id: int, actor_user_id: Optional[int] = None) -> dict:
    """Bulk-create products or activities from raw CSV text.

    ``kind`` is ``"products"`` or ``"activities"``. Returns a summary
    ``{imported, skipped, errors:[...]}``. Caller commits.
    """
    import csv as _csv
    import io

    if kind == "products":
        creator = create_product
        entity = "product"
    elif kind == "activities":
        creator = create_activity
        entity = "activity"
    else:
        raise ValueError("kind must be 'products' or 'activities'")

    imported = 0
    skipped = 0
    errors: list[str] = []
    reader = _csv.DictReader(io.StringIO(csv_text))
    for i, raw in enumerate(reader, start=2):  # row 1 is the header
        data = _coerce_csv_row(raw)
        if not data:
            skipped += 1
            continue
        try:
            creator(db, data, actor=actor or "csv_import",
                    organization_id=organization_id, actor_user_id=actor_user_id)
            imported += 1
        except Exception as exc:  # noqa: BLE001 - report, don't abort the batch
            errors.append(f"row {i} ({entity}): {exc}")
    return {"imported": imported, "skipped": skipped, "errors": errors}


# --------------------------------------------------------------------------- #
# Assignees
# --------------------------------------------------------------------------- #
def list_assignees(db: Session, include_inactive: bool = True,
                   *, organization_id: int) -> list[Assignee]:
    stmt = select(Assignee).where(Assignee.organization_id == organization_id)
    if not include_inactive:
        stmt = stmt.where(Assignee.active.is_(True))
    return list(db.execute(stmt.order_by(Assignee.full_name)).scalars().all())


def create_assignee(db: Session, data: dict, actor: Optional[str] = None,
                    *, organization_id: int, actor_user_id: Optional[int] = None) -> Assignee:
    return _create(db, Assignee, data, "assignee", organization_id, actor, actor_user_id)


def update_assignee(db: Session, assignee_id: int, data: dict, actor: Optional[str] = None,
                    *, organization_id: int, actor_user_id: Optional[int] = None) -> Optional[Assignee]:
    obj = _get_scoped(db, Assignee, assignee_id, organization_id)
    if not obj:
        return None
    return _update(db, obj, data, "assignee", organization_id, actor, actor_user_id)


def delete_or_deactivate_assignee(db: Session, assignee_id: int, actor: Optional[str] = None,
                                  *, organization_id: int, actor_user_id: Optional[int] = None) -> str:
    obj = _get_scoped(db, Assignee, assignee_id, organization_id)
    if not obj:
        return "not_found"
    refs = db.scalar(select(func.count(WorkOrder.id)).where(
        WorkOrder.assigned_to_id == assignee_id,
        WorkOrder.organization_id == organization_id)) or 0
    refs += db.scalar(select(func.count(Review.id)).where(
        Review.reviewer_id == assignee_id,
        Review.organization_id == organization_id)) or 0
    if refs > 0:
        obj.active = False
        db.flush()
        audit_service.log(db, entity_type="assignee", entity_id=assignee_id, action="deactivate",
                          organization_id=organization_id, changed_by=actor,
                          changed_by_user_id=actor_user_id, reason="has linked records")
        return "deactivated"
    audit_service.log(db, entity_type="assignee", entity_id=assignee_id, action="soft_delete",
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
    db.delete(obj)
    db.flush()
    return "deleted"


# --------------------------------------------------------------------------- #
# Products
# --------------------------------------------------------------------------- #
def list_products(db: Session, include_inactive: bool = True,
                  *, organization_id: int) -> list[Product]:
    stmt = select(Product).where(Product.organization_id == organization_id)
    if not include_inactive:
        stmt = stmt.where(Product.active.is_(True))
    return list(db.execute(stmt.order_by(Product.product_name)).scalars().all())


def create_product(db: Session, data: dict, actor: Optional[str] = None,
                   *, organization_id: int, actor_user_id: Optional[int] = None) -> Product:
    return _create(db, Product, data, "product", organization_id, actor, actor_user_id)


def update_product(db: Session, product_id: int, data: dict, actor: Optional[str] = None,
                   *, organization_id: int, actor_user_id: Optional[int] = None) -> Optional[Product]:
    obj = _get_scoped(db, Product, product_id, organization_id)
    if not obj:
        return None
    return _update(db, obj, data, "product", organization_id, actor, actor_user_id)


def delete_or_deactivate_product(db: Session, product_id: int, actor: Optional[str] = None,
                                 *, organization_id: int, actor_user_id: Optional[int] = None) -> str:
    obj = _get_scoped(db, Product, product_id, organization_id)
    if not obj:
        return "not_found"
    refs = db.scalar(select(func.count(WorkOrderItem.id)).where(
        WorkOrderItem.product_id == product_id,
        WorkOrderItem.organization_id == organization_id)) or 0
    refs += db.scalar(select(func.count(ExecutionRecord.id)).where(
        ExecutionRecord.product_id == product_id,
        ExecutionRecord.organization_id == organization_id)) or 0
    if refs > 0:
        obj.active = False
        db.flush()
        audit_service.log(db, entity_type="product", entity_id=product_id, action="deactivate",
                          organization_id=organization_id, changed_by=actor,
                          changed_by_user_id=actor_user_id, reason="has historical records")
        return "deactivated"
    audit_service.log(db, entity_type="product", entity_id=product_id, action="soft_delete",
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
    db.delete(obj)
    db.flush()
    return "deleted"


# --------------------------------------------------------------------------- #
# Activities
# --------------------------------------------------------------------------- #
def list_activities(db: Session, include_inactive: bool = True,
                    *, organization_id: int) -> list[Activity]:
    stmt = select(Activity).where(Activity.organization_id == organization_id)
    if not include_inactive:
        stmt = stmt.where(Activity.active.is_(True))
    return list(db.execute(stmt.order_by(Activity.activity_name)).scalars().all())


def create_activity(db: Session, data: dict, actor: Optional[str] = None,
                    *, organization_id: int, actor_user_id: Optional[int] = None) -> Activity:
    return _create(db, Activity, data, "activity", organization_id, actor, actor_user_id)


def update_activity(db: Session, activity_id: int, data: dict, actor: Optional[str] = None,
                    *, organization_id: int, actor_user_id: Optional[int] = None) -> Optional[Activity]:
    obj = _get_scoped(db, Activity, activity_id, organization_id)
    if not obj:
        return None
    return _update(db, obj, data, "activity", organization_id, actor, actor_user_id)


def delete_or_deactivate_activity(db: Session, activity_id: int, actor: Optional[str] = None,
                                  *, organization_id: int, actor_user_id: Optional[int] = None) -> str:
    obj = _get_scoped(db, Activity, activity_id, organization_id)
    if not obj:
        return "not_found"
    refs = db.scalar(select(func.count(WorkOrderItem.id)).where(
        WorkOrderItem.activity_id == activity_id,
        WorkOrderItem.organization_id == organization_id)) or 0
    refs += db.scalar(select(func.count(ExecutionRecord.id)).where(
        ExecutionRecord.activity_id == activity_id,
        ExecutionRecord.organization_id == organization_id)) or 0
    if refs > 0:
        obj.active = False
        db.flush()
        audit_service.log(db, entity_type="activity", entity_id=activity_id, action="deactivate",
                          organization_id=organization_id, changed_by=actor,
                          changed_by_user_id=actor_user_id, reason="has historical records")
        return "deactivated"
    audit_service.log(db, entity_type="activity", entity_id=activity_id, action="soft_delete",
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
    db.delete(obj)
    db.flush()
    return "deleted"
