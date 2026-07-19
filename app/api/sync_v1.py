"""Offline device sync (/sync/v1).

Security model: the same worker-token authorization as the existing completion
surface — every mutation carries the work-order completion token that
authorizes it (no admin session on a field device), per-IP rate limited.
Guarantees:

- **Exactly-once effect**: ``mutation_id`` (client UUID) is a unique ledger key
  (``sync_mutations``); replays return the ORIGINAL stored result.
- **Partial success**: each mutation runs in a savepoint; one failure never
  rejects the batch.
- **Conflict visibility**: server-validated state transitions; a mutation that
  no longer applies returns ``conflict`` with the canonical record, never a
  silent overwrite. Observations are append-only and always merge (revision
  chain preserved by the execution service).
"""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import rate_limit
from app.config import settings
from app.db import get_db
from app.models.integration import SyncMutation
from app.models.module_schemas import (
    SyncMutationIn,
    SyncMutationResult,
    SyncPullRequest,
    SyncPushRequest,
    SyncPushResponse,
)
from app.models.module_schemas import SyncObservationPayload
from app.models.operations import WorkOrder
from app.services import (
    event_outbox_service,
    execution_service,
    work_order_service,
    work_order_state,
)

logger = logging.getLogger("agave.sync_v1")

router = APIRouter(prefix="/sync/v1", tags=["sync"])

SUPPORTED_OPERATIONS = {"work_order.start", "observation.create", "work_order.complete"}


def _rate(db: Session, request: Request) -> None:
    rate_limit.enforce(
        db, request, scope="sync", limit=settings.sync_rate_limit,
        window_seconds=settings.rate_limit_window_seconds,
    )


def _wo_snapshot(db: Session, wo: WorkOrder) -> dict:
    items = work_order_service.get_items(db, wo.id, organization_id=wo.organization_id)
    return {
        "work_order_id": wo.id,
        "work_order_code": wo.work_order_code,
        "title": wo.title,
        "description": wo.description,
        "status": wo.status,
        "sync_version": wo.sync_version,
        "due_date": wo.due_date,
        "geolocation_required": wo.geolocation_required,
        "manual_note_required": wo.manual_note_required,
        "required_photo_evidence_count": wo.required_photo_evidence_count,
        "link_expires_at": wo.secure_link_expires_at,
        "items": [
            {
                "work_order_item_id": it.id,
                "activity_id": it.activity_id,
                "product_id": it.product_id,
                "instructions": it.instructions,
                "status": it.status,
                "required_photo_count": it.required_photo_count,
                "requires_geolocation": it.requires_geolocation,
                "requires_manual_note": it.requires_manual_note,
                "planned_surface_area_value": it.planned_surface_area_value,
                "planned_surface_area_unit": it.planned_surface_area_unit,
                "planned_dose_value": it.planned_dose_value,
                "planned_dose_unit": it.planned_dose_unit,
                "planned_total_product_value": it.planned_total_product_value,
                "planned_total_product_unit": it.planned_total_product_unit,
            }
            for it in items
        ],
    }


@router.post("/pull")
def sync_pull(body: SyncPullRequest, request: Request, db: Session = Depends(get_db)):
    """Download the current server state for the device's assigned work orders."""
    _rate(db, request)
    work_orders, errors = [], []
    for token in body.tokens:
        wo = work_order_service.find_by_token(db, token)
        if wo is None:
            errors.append({"token_prefix": token[:8], "error": "invalid_or_expired_token"})
            continue
        work_orders.append(_wo_snapshot(db, wo))
    return {
        "device_id": body.device_id,
        "work_orders": work_orders,
        "errors": errors,
        "server_time": datetime.utcnow(),
    }


def _conflict(wo: WorkOrder, message: str) -> dict:
    return {
        "message": message,
        "server_status": wo.status,
        "server_version": wo.sync_version,
    }


def _apply_mutation(db: Session, m: SyncMutationIn, device_id: str) -> SyncMutationResult:
    if m.operation not in SUPPORTED_OPERATIONS:
        return SyncMutationResult(mutation_id=m.mutation_id, status="error",
                                  error=f"unsupported operation {m.operation!r}")
    wo = work_order_service.find_by_token(db, m.token)
    if wo is None:
        # Token expired/rotated/cancelled while the device was offline. The
        # client keeps its queued evidence locally and surfaces the message.
        return SyncMutationResult(mutation_id=m.mutation_id, status="error",
                                  error="invalid_or_expired_token")

    if m.operation == "work_order.start":
        if wo.status == "in_progress":
            # Idempotent: the device (or another crew member) already started it.
            return SyncMutationResult(mutation_id=m.mutation_id, status="applied",
                                      server_version=wo.sync_version,
                                      result={"status": wo.status})
        payload = m.payload or {}
        try:
            work_order_state.transition(
                db, wo, "in_progress",
                actor=payload.get("actor") or device_id, actor_type="device",
                device_id=device_id,
                gps_latitude=payload.get("gps_latitude"),
                gps_longitude=payload.get("gps_longitude"),
                correlation_id=m.mutation_id, source="sync",
            )
        except work_order_state.InvalidTransition as exc:
            return SyncMutationResult(mutation_id=m.mutation_id, status="conflict",
                                      server_version=wo.sync_version,
                                      conflict=_conflict(wo, str(exc)))
        return SyncMutationResult(mutation_id=m.mutation_id, status="applied",
                                  server_version=wo.sync_version,
                                  result={"status": wo.status})

    if m.operation == "observation.create":
        payload = SyncObservationPayload(**(m.payload or {}))
        result = execution_service.submit_execution(db, wo, payload)
        return SyncMutationResult(mutation_id=m.mutation_id, status="applied",
                                  server_version=wo.sync_version, result=result)

    # work_order.complete
    if wo.status == "completed":
        return SyncMutationResult(mutation_id=m.mutation_id, status="applied",
                                  server_version=wo.sync_version,
                                  result={"status": wo.status})
    payload = m.payload or {}
    try:
        work_order_state.transition(
            db, wo, "completed",
            actor=payload.get("actor") or device_id, actor_type="device",
            device_id=device_id, reason=payload.get("completion_summary"),
            gps_latitude=payload.get("gps_latitude"),
            gps_longitude=payload.get("gps_longitude"),
            correlation_id=m.mutation_id, source="sync",
        )
    except work_order_state.InvalidTransition as exc:
        return SyncMutationResult(mutation_id=m.mutation_id, status="conflict",
                                  server_version=wo.sync_version,
                                  conflict=_conflict(wo, str(exc)))
    return SyncMutationResult(mutation_id=m.mutation_id, status="applied",
                              server_version=wo.sync_version,
                              result={"status": wo.status})


@router.post("/push", response_model=SyncPushResponse)
def sync_push(body: SyncPushRequest, request: Request, db: Session = Depends(get_db)):
    _rate(db, request)
    results: list[SyncMutationResult] = []
    for m in body.mutations:
        # Exactly-once: a replayed mutation returns its ORIGINAL result.
        prior = db.execute(
            select(SyncMutation).where(SyncMutation.mutation_id == m.mutation_id).limit(1)
        ).scalars().first()
        if prior is not None:
            results.append(SyncMutationResult(
                mutation_id=m.mutation_id, status="duplicate",
                server_version=(prior.result_json or {}).get("server_version"),
                result=(prior.result_json or {}).get("result"),
            ))
            continue

        savepoint = db.begin_nested()
        try:
            res = _apply_mutation(db, m, body.device_id)
            if res.status in {"conflict", "error"}:
                # Roll back any half-applied domain writes but keep the ledger row.
                savepoint.rollback()
            else:
                savepoint.commit()
        except Exception as exc:  # one bad mutation never rejects the batch
            savepoint.rollback()
            logger.warning("Sync mutation %s failed: %s", m.mutation_id, exc)
            res = SyncMutationResult(mutation_id=m.mutation_id, status="error",
                                     error=str(exc)[:500])

        wo_for_ledger = work_order_service.find_by_token(db, m.token)
        db.add(SyncMutation(
            mutation_id=m.mutation_id,
            device_id=body.device_id,
            entity_type=m.operation.split(".")[0],
            operation=m.operation,
            base_version=m.base_version,
            client_timestamp=(
                m.client_timestamp.replace(tzinfo=None) if m.client_timestamp else None
            ),
            organization_id=wo_for_ledger.organization_id if wo_for_ledger else None,
            work_order_id=wo_for_ledger.id if wo_for_ledger else None,
            status=res.status,
            result_json={"server_version": res.server_version, "result": res.result,
                         "error": res.error, "conflict": res.conflict},
        ))
        db.flush()
        results.append(res)
    db.commit()
    return SyncPushResponse(device_id=body.device_id, results=results,
                            server_time=datetime.utcnow())


@router.get("/status")
def sync_status(device_id: str, request: Request, db: Session = Depends(get_db)):
    """Device-facing sync health: this device's ledger counts + outbox totals.
    Aggregate numbers only — no tenant data."""
    _rate(db, request)
    counts = dict(db.execute(
        select(SyncMutation.status, func.count())
        .where(SyncMutation.device_id == device_id)
        .group_by(SyncMutation.status)
    ).all())
    return {
        "device_id": device_id,
        "mutations": {k: int(v) for k, v in counts.items()},
        "event_outbox": event_outbox_service.outbox_health(db),
        "server_time": datetime.utcnow(),
    }
