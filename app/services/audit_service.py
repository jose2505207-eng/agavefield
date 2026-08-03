"""Audit trail (FDA-style). Records every important create/update/review/send
action with before/after values and actor identity. Append-only by design.
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.operations import AuditLog

logger = logging.getLogger("agave.audit")


def log(
    db: Session,
    *,
    entity_type: str,
    entity_id: Optional[int],
    action: str,
    new_values: Optional[dict] = None,
    old_values: Optional[dict] = None,
    organization_id: Optional[int] = None,
    changed_by: Optional[str] = None,
    changed_by_email: Optional[str] = None,
    changed_by_user_id: Optional[int] = None,
    reason: Optional[str] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> AuditLog:
    entry = AuditLog(
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        new_values_json=_jsonable(new_values),
        old_values_json=_jsonable(old_values),
        organization_id=organization_id,
        changed_by=changed_by,
        changed_by_email=changed_by_email,
        changed_by_user_id=changed_by_user_id,
        reason=reason,
        ip_address=ip_address,
        user_agent=(user_agent or "")[:512] or None,
    )
    db.add(entry)
    db.flush()
    return entry


def _jsonable(values: Optional[dict]) -> Optional[dict]:
    """Coerce values to JSON-safe primitives (datetimes -> iso)."""
    if not values:
        return values
    out = {}
    for k, v in values.items():
        if hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        elif isinstance(v, (str, int, float, bool, type(None), list, dict)):
            out[k] = v
        else:
            out[k] = str(v)
    return out


def recent(
    db: Session,
    *,
    organization_id: int,
    entity_type: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = 200,
) -> list[AuditLog]:
    """Org-wide audit feed (newest first) powering the Audit Trail screen.

    Strictly tenant-filtered: ``organization_id`` is required, so rows logged
    without an org (legacy/system) are never exposed to a tenant caller.
    """
    stmt = select(AuditLog).where(AuditLog.organization_id == organization_id)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    return list(
        db.execute(stmt.order_by(AuditLog.id.desc()).limit(limit)).scalars().all()
    )


def history(
    db: Session,
    entity_type: str,
    entity_id: int,
    limit: int = 200,
    *,
    organization_id: Optional[int] = None,
) -> list[AuditLog]:
    """Audit trail for one entity. Pass ``organization_id`` on every tenant
    read — rows logged without an org (legacy/system) stay visible only to
    machine callers that pass ``organization_id=None`` explicitly."""
    stmt = select(AuditLog).where(
        AuditLog.entity_type == entity_type, AuditLog.entity_id == entity_id
    )
    if organization_id is not None:
        stmt = stmt.where(AuditLog.organization_id == organization_id)
    return list(
        db.execute(
            stmt.order_by(AuditLog.timestamp.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
