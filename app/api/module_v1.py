"""Versioned Open Roots module API (/module/v1).

Machine-to-machine surface: Open Roots authenticates with short-lived
HMAC-signed service tokens (``app/services/module_auth``). Discovery endpoints
(manifest / health / readiness / capabilities) are public and safe; everything
else requires a valid service token and acts ONLY inside the organization the
token is scoped to. Disabled (503) unless OPEN_ROOTS_CLIENT_SECRET is set —
a standalone deployment exposes no machine surface.
"""
from __future__ import annotations

import hmac as _hmac
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models.integration import SyncMutation
from app.models.module_schemas import (
    FieldMapRequest,
    InterventionRequest,
    ModuleWorkOrderOut,
    ProjectMapRequest,
    TransitionRequest,
    WorkspaceMapRequest,
)
from app.models.operations import Organization, WorkOrder
from app.services import (
    event_outbox_service,
    external_ref_service,
    module_auth,
    module_manifest,
    module_service,
    work_order_state,
)
from app.services.module_auth import ModuleAuthError, ServiceTokenClaims

logger = logging.getLogger("agave.module_v1")

router = APIRouter(prefix="/module/v1", tags=["module"])


# --------------------------------------------------------------------------- #
# Auth dependencies
# --------------------------------------------------------------------------- #
def service_claims(
    authorization: Optional[str] = Header(default=None),
) -> ServiceTokenClaims:
    if not module_auth.module_enabled():
        raise HTTPException(503, "Open Roots module integration is not configured")
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(401, "Missing service token")
    try:
        return module_auth.validate_service_token(token.strip())
    except ModuleAuthError as exc:
        raise HTTPException(401, str(exc))


def _scoped_org(db: Session, claims: ServiceTokenClaims,
                body_external_org: Optional[str] = None) -> Organization:
    """Resolve the LOCAL organization a call acts for.

    The token's ``org`` claim is authoritative; a body-supplied external org id
    must match it (a token for org A can never act on org B)."""
    external_org = claims.external_org_id or body_external_org
    if not external_org:
        raise HTTPException(400, "No organization scope (token 'org' claim required)")
    if body_external_org and claims.external_org_id and body_external_org != claims.external_org_id:
        raise HTTPException(403, "Organization scope mismatch between token and request")
    org = module_service.resolve_local_org(db, external_org)
    if org is None:
        raise HTTPException(404, f"External organization {external_org} is not mapped; "
                                 "create the workspace first (POST /module/v1/workspaces)")
    return org


# --------------------------------------------------------------------------- #
# Discovery (public, no sensitive data)
# --------------------------------------------------------------------------- #
@router.get("/manifest")
def manifest():
    return module_manifest.load_manifest()


@router.get("/capabilities")
def capabilities():
    m = module_manifest.load_manifest()
    return {
        "module_id": m["module_id"],
        "version": m["version"],
        "capabilities": m["capabilities"],
        "events_published": m["events_published"],
        "events_consumed": m["events_consumed"],
        "deployment_mode": settings.agave_deployment_mode,
        "module_enabled": module_auth.module_enabled(),
    }


@router.get("/health")
def health(db: Session = Depends(get_db)):
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "module_version": settings.module_version,
        "deployment_mode": settings.agave_deployment_mode,
        "database": "ok" if db_ok else "unreachable",
        "storage_provider": settings.storage_provider,
    }


@router.get("/readiness")
def readiness(db: Session = Depends(get_db)):
    problems: list[str] = []
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        problems.append("database unreachable")
    outbox = {}
    sync_pending = 0
    try:
        outbox = event_outbox_service.outbox_health(db)
        from sqlalchemy import func

        sync_pending = int(db.execute(
            select(func.count()).select_from(SyncMutation).where(SyncMutation.status == "error")
        ).scalar() or 0)
    except Exception:
        problems.append("integration tables missing (run migrations)")
    return {
        "ready": not problems,
        "problems": problems,
        "module_version": settings.module_version,
        "module_enabled": module_auth.module_enabled(),
        "event_outbox": outbox,
        "sync_mutations_errored": sync_pending,
    }


# --------------------------------------------------------------------------- #
# Context mapping (workspace / project / field)
# --------------------------------------------------------------------------- #
@router.post("/workspaces", status_code=201)
def create_workspace(
    body: WorkspaceMapRequest,
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    if claims.external_org_id and claims.external_org_id != body.external_organization_id:
        raise HTTPException(403, "Organization scope mismatch between token and request")
    result = module_service.map_workspace(
        db, external_organization_id=body.external_organization_id,
        name=body.name, metadata=body.metadata,
    )
    db.commit()
    return result


@router.get("/workspaces/{external_organization_id}")
def get_workspace(
    external_organization_id: str,
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    org = _scoped_org(db, claims, external_organization_id)
    return {"workspace_id": org.id, "name": org.name,
            "external_organization_id": external_organization_id}


@router.post("/projects", status_code=201)
def create_project(
    body: ProjectMapRequest,
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    org = _scoped_org(db, claims, body.external_organization_id)
    result = module_service.map_project(
        db, org=org, external_project_id=body.external_project_id,
        name=body.name, metadata=body.metadata,
    )
    db.commit()
    return result


@router.get("/projects/{external_project_id}")
def get_project(
    external_project_id: str,
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    ref = external_ref_service.find(db, resource_type="project", external_id=external_project_id)
    if ref is None:
        raise HTTPException(404, "Project not mapped")
    org = _scoped_org(db, claims)
    if ref.organization_id != org.id:
        raise HTTPException(404, "Project not mapped")  # cross-tenant looks nonexistent
    return {"project_ref_id": ref.id, "external_project_id": external_project_id,
            "name": (ref.metadata_json or {}).get("name"), "workspace_id": ref.organization_id}


@router.post("/fields", status_code=201)
def create_field(
    body: FieldMapRequest,
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    org = _scoped_org(db, claims, body.external_organization_id)
    result = module_service.map_field(
        db, org=org, external_field_id=body.external_field_id, name=body.name,
        municipality=body.municipality, state=body.state,
        boundary_geojson=body.boundary_geojson, metadata=body.metadata,
    )
    db.commit()
    return result


# --------------------------------------------------------------------------- #
# Work orders (approved interventions; lifecycle)
# --------------------------------------------------------------------------- #
@router.post("/work-orders", response_model=ModuleWorkOrderOut, status_code=201)
def create_work_order_from_intervention(
    body: InterventionRequest,
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    org = _scoped_org(db, claims, body.external_organization_id)
    wo, replayed = module_service.create_intervention_work_order(db, org=org, req=body)
    db.commit()
    return module_service.work_order_out(wo, replayed=replayed)


@router.get("/work-orders")
def list_work_orders(
    status: Optional[str] = None,
    limit: int = 100,
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    org = _scoped_org(db, claims)
    stmt = select(WorkOrder).where(
        WorkOrder.organization_id == org.id, WorkOrder.deleted_at.is_(None)
    )
    if status:
        stmt = stmt.where(WorkOrder.status == status)
    rows = db.execute(stmt.order_by(WorkOrder.id.desc()).limit(min(limit, 200))).scalars().all()
    return {"work_orders": [module_service.work_order_out(w) for w in rows]}


def _module_wo(db: Session, work_order_id: int, org: Organization) -> WorkOrder:
    wo = db.get(WorkOrder, work_order_id)
    if wo is None or wo.organization_id != org.id or wo.deleted_at is not None:
        raise HTTPException(404, "Work order not found")
    return wo


@router.get("/work-orders/{work_order_id}", response_model=ModuleWorkOrderOut)
def get_work_order(
    work_order_id: int,
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    org = _scoped_org(db, claims)
    return module_service.work_order_out(_module_wo(db, work_order_id, org))


@router.get("/work-orders/{work_order_id}/transitions")
def get_work_order_transitions(
    work_order_id: int,
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    org = _scoped_org(db, claims)
    wo = _module_wo(db, work_order_id, org)
    rows = work_order_state.transitions_for(db, wo.id, organization_id=org.id)
    return {"work_order_id": wo.id, "transitions": [
        {"from_status": t.from_status, "to_status": t.to_status, "actor": t.actor,
         "actor_type": t.actor_type, "reason": t.reason, "source": t.source,
         "correlation_id": t.correlation_id, "created_at": t.created_at}
        for t in rows
    ]}


def _do_transition(db: Session, wo: WorkOrder, to_status: str, body: TransitionRequest):
    try:
        work_order_state.transition(
            db, wo, to_status, actor=body.actor or module_service.MODULE_ACTOR,
            actor_type="open_roots", reason=body.reason,
            correlation_id=body.correlation_id, source="module",
        )
    except work_order_state.InvalidTransition as exc:
        raise HTTPException(409, str(exc))
    db.commit()
    return module_service.work_order_out(wo)


@router.post("/work-orders/{work_order_id}/assign", response_model=ModuleWorkOrderOut)
def assign_work_order(work_order_id: int, body: TransitionRequest,
                      claims: ServiceTokenClaims = Depends(service_claims),
                      db: Session = Depends(get_db)):
    org = _scoped_org(db, claims)
    return _do_transition(db, _module_wo(db, work_order_id, org), "assigned", body)


@router.post("/work-orders/{work_order_id}/start", response_model=ModuleWorkOrderOut)
def start_work_order(work_order_id: int, body: TransitionRequest,
                     claims: ServiceTokenClaims = Depends(service_claims),
                     db: Session = Depends(get_db)):
    org = _scoped_org(db, claims)
    return _do_transition(db, _module_wo(db, work_order_id, org), "in_progress", body)


@router.post("/work-orders/{work_order_id}/pause", response_model=ModuleWorkOrderOut)
def pause_work_order(work_order_id: int, body: TransitionRequest,
                     claims: ServiceTokenClaims = Depends(service_claims),
                     db: Session = Depends(get_db)):
    org = _scoped_org(db, claims)
    return _do_transition(db, _module_wo(db, work_order_id, org), "paused", body)


@router.post("/work-orders/{work_order_id}/complete", response_model=ModuleWorkOrderOut)
def complete_work_order(work_order_id: int, body: TransitionRequest,
                        claims: ServiceTokenClaims = Depends(service_claims),
                        db: Session = Depends(get_db)):
    org = _scoped_org(db, claims)
    return _do_transition(db, _module_wo(db, work_order_id, org), "completed", body)


@router.post("/work-orders/{work_order_id}/cancel", response_model=ModuleWorkOrderOut)
def cancel_work_order(work_order_id: int, body: TransitionRequest,
                      claims: ServiceTokenClaims = Depends(service_claims),
                      db: Session = Depends(get_db)):
    org = _scoped_org(db, claims)
    wo = _module_wo(db, work_order_id, org)
    result = _do_transition(db, wo, "cancelled", body)
    # A cancelled order must reject any outstanding worker link immediately.
    wo.secure_access_token_hash = None
    wo.secure_link_expires_at = None
    db.commit()
    return result


# --------------------------------------------------------------------------- #
# Outbox delivery + inbound webhook
# --------------------------------------------------------------------------- #
@router.post("/outbox/deliver")
def deliver_outbox(
    claims: ServiceTokenClaims = Depends(service_claims),
    db: Session = Depends(get_db),
):
    """Serverless-safe delivery trigger (cron or Open Roots poke)."""
    result = event_outbox_service.deliver_pending(db)
    db.commit()
    return result


@router.post("/webhooks/open-roots", status_code=202)
async def open_roots_webhook(
    request: Request,
    x_open_roots_signature: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Signed event receiver. Duplicates and unknown event types are ACKed
    (202) so Open Roots never retries forever; processing is idempotent via a
    processed-event reference ledger."""
    if not module_auth.module_enabled():
        raise HTTPException(503, "Open Roots module integration is not configured")
    body = await request.body()
    secret = settings.open_roots_webhook_secret or settings.open_roots_client_secret
    expected = event_outbox_service.sign_payload(body, secret)
    if not (x_open_roots_signature and _hmac.compare_digest(x_open_roots_signature, expected)):
        raise HTTPException(401, "Bad webhook signature")

    import json as _json

    try:
        event = _json.loads(body)
    except Exception:
        raise HTTPException(400, "Invalid JSON body")
    event_id = str(event.get("event_id") or "")
    event_type = str(event.get("event_type") or "")
    if not event_id or not event_type:
        raise HTTPException(400, "event_id and event_type are required")

    # Idempotent consumption: processed event ids persist in the reference
    # ledger; redelivery and out-of-order duplicates are safely ACKed.
    if external_ref_service.find(db, resource_type="processed_event", external_id=event_id):
        return {"status": "duplicate", "event_id": event_id}

    handled = "acknowledged"
    if event_type in {"openroots.intervention.approved", "openroots.work_order.requested"}:
        try:
            req = InterventionRequest(**(event.get("data") or {}))
        except Exception as exc:
            raise HTTPException(422, f"Invalid intervention payload: {exc}")
        org = module_service.resolve_local_org(db, req.external_organization_id)
        if org is None:
            raise HTTPException(409, "External organization is not mapped yet")
        wo, replayed = module_service.create_intervention_work_order(db, org=org, req=req)
        handled = f"work_order:{wo.id}" + (":replayed" if replayed else "")

    external_ref_service.upsert(
        db, resource_type="processed_event", external_id=event_id,
        local_entity_type="event", local_entity_id=None, organization_id=None,
        metadata={"event_type": event_type, "handled": handled},
    )
    db.commit()
    return {"status": "accepted", "event_id": event_id, "handled": handled}
