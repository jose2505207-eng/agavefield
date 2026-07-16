"""Audit trail read API."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.rbac import tenant_context
from app.db import get_db
from app.services import audit_service
from app.services.tenancy import TenantContext

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("/{entity_type}/{entity_id}")
def audit_history(entity_type: str, entity_id: int,
                  db: Session = Depends(get_db),
                  ctx: TenantContext = Depends(tenant_context)):
    # Org filter is mandatory: a cross-org entity id yields an empty history,
    # indistinguishable from a nonexistent entity.
    rows = audit_service.history(db, entity_type, entity_id,
                                 organization_id=ctx.organization_id)
    return [
        {
            "id": r.id,
            "action": r.action,
            "changed_by": r.changed_by,
            "timestamp": r.timestamp,
            "old_values": r.old_values_json,
            "new_values": r.new_values_json,
            "reason": r.reason,
        }
        for r in rows
    ]
