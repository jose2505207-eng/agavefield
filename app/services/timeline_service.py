"""Timeline reads — the permanent life history of a field/lot/zone/passport.

Tenancy (Phase 1): every read carries a mandatory ``organization_id`` filter,
so one tenant's history is never visible to another.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.operations import TimelineEvent


def entity_for_work_order(wo) -> tuple[str, Optional[int]]:
    """Pick the timeline entity a work order's events hang off.

    Preference order lot → field → the work order itself. The ``work_order``
    fallback exists because an order without a lot/field used to produce NO
    timeline rows at all, silently breaking the "permanent, append-only"
    record for any order created before the lot was known.
    """
    if wo is None:
        return "work_order", None
    if wo.lot_id:
        return "lot", wo.lot_id
    if wo.field_id:
        return "field", wo.field_id
    return "work_order", wo.id


def for_entity(db: Session, entity_type: str, entity_id: int, *,
               organization_id: int, limit: int = 200) -> list[TimelineEvent]:
    return list(
        db.execute(
            select(TimelineEvent)
            .where(
                TimelineEvent.entity_type == entity_type,
                TimelineEvent.entity_id == entity_id,
                TimelineEvent.organization_id == organization_id,
            )
            .order_by(TimelineEvent.event_datetime.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )


def recent(db: Session, *, organization_id: int, entity_type: Optional[str] = None,
           limit: int = 200) -> list[TimelineEvent]:
    stmt = select(TimelineEvent).where(TimelineEvent.organization_id == organization_id)
    if entity_type:
        stmt = stmt.where(TimelineEvent.entity_type == entity_type)
    return list(db.execute(stmt.order_by(TimelineEvent.event_datetime.desc()).limit(limit)).scalars().all())
