"""Open Roots module operations: context mapping + idempotent interventions.

All mappings go through ``external_ref_service`` (Open Roots ids are never
local PKs). An approved intervention creates EXACTLY ONE work order no matter
how many times it is delivered (REST retry, webhook redelivery, out-of-order
duplication): idempotency is keyed on the workflow external reference, backed
by a DB unique constraint.
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.database import Farm
from app.models.operations import Organization, WorkOrder
from app.services import (
    audit_service,
    event_outbox_service,
    external_ref_service,
    work_order_service,
    work_order_state,
)

logger = logging.getLogger("agave.module")

MODULE_ACTOR = "open_roots"


class UnmappedOrganization(Exception):
    """The external organization has no local workspace mapping yet."""


def resolve_local_org(db: Session, external_org_id: str) -> Optional[Organization]:
    ref = external_ref_service.find(db, resource_type="organization", external_id=external_org_id)
    if ref is None or ref.local_entity_id is None:
        return None
    org = db.get(Organization, ref.local_entity_id)
    if org is None or not org.is_active:
        return None
    return org


def map_workspace(db: Session, *, external_organization_id: str, name: str,
                  metadata: Optional[dict] = None) -> dict:
    """Open Roots organization -> local Organization (workspace). Idempotent."""
    ref = external_ref_service.find(db, resource_type="organization",
                                    external_id=external_organization_id)
    if ref is not None and ref.local_entity_id is not None:
        org = db.get(Organization, ref.local_entity_id)
        if org is not None:
            if metadata is not None:
                ref.metadata_json = metadata
                db.flush()
            return {"workspace_id": org.id, "name": org.name,
                    "external_organization_id": external_organization_id, "created": False}

    slug_base = "or-" + "".join(c if c.isalnum() else "-" for c in external_organization_id.lower())[:56]
    org = Organization(name=name, slug=slug_base, description="Open Roots workspace projection")
    db.add(org)
    try:
        db.flush()
    except IntegrityError:
        # Slug collision (re-mapped org with a stale ref) — disambiguate.
        db.rollback()
        import secrets

        org = Organization(name=name, slug=f"{slug_base[:48]}-{secrets.token_hex(3)}",
                           description="Open Roots workspace projection")
        db.add(org)
        db.flush()
    external_ref_service.upsert(
        db, resource_type="organization", external_id=external_organization_id,
        local_entity_type="organization", local_entity_id=org.id,
        organization_id=org.id, metadata=metadata,
    )
    audit_service.log(db, entity_type="organization", entity_id=org.id, action="module_map",
                      new_values={"external_organization_id": external_organization_id},
                      organization_id=org.id, changed_by=MODULE_ACTOR)
    return {"workspace_id": org.id, "name": org.name,
            "external_organization_id": external_organization_id, "created": True}


def map_project(db: Session, *, org: Organization, external_project_id: str,
                name: str, metadata: Optional[dict] = None) -> dict:
    """Open Roots project -> local projection (external reference only).

    AgaveField has no first-class project table; the projection lives in the
    reference row and work orders carry the external project id in provenance.
    """
    meta = dict(metadata or {})
    meta["name"] = name
    ref, created = external_ref_service.upsert(
        db, resource_type="project", external_id=external_project_id,
        local_entity_type="project_ref", local_entity_id=None,
        organization_id=org.id, metadata=meta,
    )
    return {"project_ref_id": ref.id, "external_project_id": external_project_id,
            "name": name, "workspace_id": org.id, "created": created}


def map_field(db: Session, *, org: Organization, external_field_id: str, name: str,
              municipality: Optional[str] = None, state: Optional[str] = None,
              boundary_geojson: Optional[dict] = None,
              metadata: Optional[dict] = None) -> dict:
    """Open Roots field -> local Farm projection. Idempotent."""
    ref = external_ref_service.find(db, resource_type="field", external_id=external_field_id)
    if ref is not None and ref.local_entity_id is not None:
        farm = db.get(Farm, ref.local_entity_id)
        if farm is not None and farm.organization_id == org.id:
            farm.name = name  # projections refresh; they are references, not records
            if metadata is not None or boundary_geojson is not None:
                ref.metadata_json = {**(metadata or {}), "boundary_geojson": boundary_geojson}
            db.flush()
            return {"field_id": farm.id, "name": farm.name,
                    "external_field_id": external_field_id, "created": False}

    farm = Farm(name=name, municipality=municipality, organization_id=org.id,
                **({"state": state} if state else {}))
    db.add(farm)
    db.flush()
    external_ref_service.upsert(
        db, resource_type="field", external_id=external_field_id,
        local_entity_type="farm", local_entity_id=farm.id,
        organization_id=org.id,
        metadata={**(metadata or {}), "boundary_geojson": boundary_geojson},
    )
    audit_service.log(db, entity_type="farm", entity_id=farm.id, action="module_map",
                      new_values={"external_field_id": external_field_id},
                      organization_id=org.id, changed_by=MODULE_ACTOR)
    return {"field_id": farm.id, "name": farm.name,
            "external_field_id": external_field_id, "created": True}


def create_intervention_work_order(db: Session, *, org: Organization, req) -> tuple[WorkOrder, bool]:
    """Approved intervention -> exactly one work order. Returns (wo, replayed).

    Idempotency key: the (open_roots, workflow, external_workflow_id) external
    reference, enforced by a DB unique constraint (race-safe).
    """
    existing = external_ref_service.find(db, resource_type="workflow",
                                         external_id=req.external_workflow_id)
    if existing is not None and existing.local_entity_id is not None:
        wo = db.get(WorkOrder, existing.local_entity_id)
        if wo is not None:
            return wo, True

    field_id = None
    if req.external_field_id:
        field_ref = external_ref_service.find(db, resource_type="field",
                                              external_id=req.external_field_id)
        if field_ref and field_ref.local_entity_id:
            farm = db.get(Farm, field_ref.local_entity_id)
            if farm is not None and farm.organization_id == org.id:
                field_id = farm.id

    description = req.description or ""
    if req.warnings:
        description += "\n\nSource warnings:\n- " + "\n- ".join(req.warnings)
    data = {
        "title": req.title,
        "description": description.strip() or None,
        "field_id": field_id,
    }
    items = [
        {k: v for k, v in {
            "activity_id": it.activity_id,
            "instructions": it.instructions,
            "planned_surface_area_value": it.planned_surface_area_value,
            "planned_surface_area_unit": it.planned_surface_area_unit,
        }.items() if v is not None}
        for it in req.items if it.activity_id is not None
    ]
    wo = work_order_service.create_work_order(
        db, data, items, actor=MODULE_ACTOR, organization_id=org.id,
    )
    wo.source = "open_roots"
    wo.source_module = req.source_module
    wo.source_resource_type = req.source_resource_type
    wo.source_resource_id = req.source_resource_id
    wo.external_workflow_id = req.external_workflow_id
    db.flush()

    try:
        external_ref_service.upsert(
            db, resource_type="workflow", external_id=req.external_workflow_id,
            local_entity_type="work_order", local_entity_id=wo.id,
            organization_id=org.id,
            metadata={"source_module": req.source_module,
                      "source_resource_id": req.source_resource_id},
        )
    except IntegrityError:
        # Concurrent duplicate delivery won the race: keep ITS work order.
        db.rollback()
        existing = external_ref_service.find(db, resource_type="workflow",
                                             external_id=req.external_workflow_id)
        if existing is not None and existing.local_entity_id is not None:
            prior = db.get(WorkOrder, existing.local_entity_id)
            if prior is not None:
                return prior, True
        raise

    event_outbox_service.emit(
        db, event_type="agave.work_order.created", organization_id=org.id,
        correlation_id=req.correlation_id or req.external_workflow_id,
        actor={"type": "service", "id": MODULE_ACTOR},
        project_external_id=req.external_project_id,
        field_external_id=req.external_field_id,
        data={
            "work_order_id": wo.id, "work_order_code": wo.work_order_code,
            "title": wo.title, "status": wo.status,
            "external_workflow_id": req.external_workflow_id,
            "source_module": req.source_module,
            "source_resource_type": req.source_resource_type,
            "source_resource_id": req.source_resource_id,
        },
    )
    # It arrived approved (Open Roots owns the human review step).
    work_order_state.transition(
        db, wo, "approved", actor=MODULE_ACTOR, actor_type="open_roots",
        reason="Approved intervention received from Open Roots",
        correlation_id=req.correlation_id or req.external_workflow_id, source="module",
    )
    logger.info("Intervention %s -> work order %s", req.external_workflow_id, wo.work_order_code)
    return wo, False


def work_order_out(wo: WorkOrder, *, replayed: bool = False) -> dict:
    return {
        "work_order_id": wo.id,
        "work_order_code": wo.work_order_code,
        "title": wo.title,
        "status": wo.status,
        "sync_version": wo.sync_version,
        "source": wo.source,
        "source_module": wo.source_module,
        "source_resource_type": wo.source_resource_type,
        "source_resource_id": wo.source_resource_id,
        "external_workflow_id": wo.external_workflow_id,
        "created_at": wo.created_at,
        "started_at": wo.started_at,
        "submitted_at": wo.submitted_at,
        "completed_at": wo.completed_at,
        "cancelled_at": wo.cancelled_at,
        "idempotent_replay": replayed,
    }
