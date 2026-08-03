"""Audit trail read API."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.rbac import require_ctx_any_permission, tenant_context
from app.db import get_db
from app.services import audit_service
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api/audit", tags=["audit"])


def _serialize(r) -> dict:
    return {
        "id": r.id,
        "entity_type": r.entity_type,
        "entity_id": r.entity_id,
        "action": r.action,
        "changed_by": r.changed_by,
        "changed_by_email": r.changed_by_email,
        "timestamp": r.timestamp,
        "old_values": r.old_values_json,
        "new_values": r.new_values_json,
        "reason": r.reason,
    }


@router.get("")
def audit_feed(
    entity_type: Optional[str] = None,
    action: Optional[str] = None,
    limit: int = Query(200, le=500),
    db: Session = Depends(get_db),
    # The whole-org trail is a compliance surface: gated on export/settings
    # rights, unlike the per-entity history which any org member may read.
    ctx: TenantContext = Depends(
        require_ctx_any_permission("can_export_data", "can_manage_org_settings")
    ),
):
    rows = audit_service.recent(
        db, organization_id=ctx.organization_id,
        entity_type=entity_type, action=action, limit=limit,
    )
    return [_serialize(r) for r in rows]


@router.get("/{entity_type}/{entity_id}")
def audit_history(entity_type: str, entity_id: int,
                  db: Session = Depends(get_db),
                  ctx: TenantContext = Depends(tenant_context)):
    # Org filter is mandatory: a cross-org entity id yields an empty history,
    # indistinguishable from a nonexistent entity.
    rows = audit_service.history(db, entity_type, entity_id,
                                 organization_id=ctx.organization_id)
    return [_serialize(r) for r in rows]
