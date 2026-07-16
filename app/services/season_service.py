"""CRUD for the Season directory (crop cycles / campaigns).

History-safe: seasons referenced by work orders are never hard deleted — they
are deactivated. Every mutation is written to the audit log. Mirrors the
patterns in app/services/catalog_service.py.

Tenancy (Phase 1): every function takes a required keyword-only
``organization_id``. Reads filter by it, inserts set it, and by-id lookups
verify it — a cross-org id behaves exactly like a nonexistent one.
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.operations import Season, WorkOrder
from app.services import audit_service

logger = logging.getLogger("agave.season")


def _get_scoped(db: Session, season_id: int, organization_id: int) -> Optional[Season]:
    obj = db.get(Season, season_id)
    if obj is None or obj.organization_id != organization_id:
        return None
    return obj


def _create(db: Session, data: dict, organization_id: int,
            actor: Optional[str], actor_user_id: Optional[int]) -> Season:
    payload = {k: v for k, v in data.items() if v is not None}
    payload.pop("organization_id", None)  # never trust client-supplied org
    obj = Season(**payload, organization_id=organization_id)
    db.add(obj)
    db.flush()
    audit_service.log(db, entity_type="season", entity_id=obj.id, action="create",
                      new_values=data, organization_id=organization_id,
                      changed_by=actor or data.get("created_by"),
                      changed_by_user_id=actor_user_id)
    return obj


def _update(db: Session, obj: Season, data: dict, organization_id: int,
            actor: Optional[str], actor_user_id: Optional[int]) -> Season:
    old = {k: getattr(obj, k) for k in data if hasattr(obj, k)}
    for k, v in data.items():
        if k == "organization_id":
            continue  # tenant ownership is immutable
        if v is not None and hasattr(obj, k):
            setattr(obj, k, v)
    db.flush()
    audit_service.log(db, entity_type="season", entity_id=obj.id, action="update",
                      old_values=old, new_values=data, organization_id=organization_id,
                      changed_by=actor, changed_by_user_id=actor_user_id)
    return obj


def list_seasons(db: Session, include_inactive: bool = True,
                 *, organization_id: int) -> list[Season]:
    stmt = select(Season).where(Season.organization_id == organization_id)
    if not include_inactive:
        stmt = stmt.where(Season.active.is_(True))
    return list(db.execute(stmt.order_by(Season.name)).scalars().all())


def get_season(db: Session, season_id: int, *, organization_id: int) -> Optional[Season]:
    return _get_scoped(db, season_id, organization_id)


def create_season(db: Session, data: dict, actor: Optional[str] = None,
                  *, organization_id: int, actor_user_id: Optional[int] = None) -> Season:
    return _create(db, data, organization_id, actor, actor_user_id)


def update_season(db: Session, season_id: int, data: dict, actor: Optional[str] = None,
                  *, organization_id: int, actor_user_id: Optional[int] = None) -> Optional[Season]:
    obj = _get_scoped(db, season_id, organization_id)
    if not obj:
        return None
    return _update(db, obj, data, organization_id, actor, actor_user_id)


def delete_or_deactivate_season(db: Session, season_id: int, actor: Optional[str] = None,
                                *, organization_id: int, actor_user_id: Optional[int] = None) -> str:
    obj = _get_scoped(db, season_id, organization_id)
    if not obj:
        return "not_found"
    # WorkOrder.season_id is a plain Integer that logically references seasons.id.
    refs = db.scalar(select(func.count(WorkOrder.id)).where(
        WorkOrder.season_id == season_id,
        WorkOrder.organization_id == organization_id)) or 0
    if refs > 0:
        obj.active = False
        db.flush()
        audit_service.log(db, entity_type="season", entity_id=season_id, action="deactivate",
                          organization_id=organization_id, changed_by=actor,
                          changed_by_user_id=actor_user_id, reason="has linked work orders")
        return "deactivated"
    audit_service.log(db, entity_type="season", entity_id=season_id, action="soft_delete",
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
    db.delete(obj)
    db.flush()
    return "deleted"
