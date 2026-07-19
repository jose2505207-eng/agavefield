"""Work-order state machine (domain layer).

Single authority for status transitions. Every transition:
- is validated against ``ALLOWED_TRANSITIONS`` (module/sync paths enforce;
  legacy admin paths record without enforcement this slice — see below),
- appends an immutable ``WorkOrderTransition`` row (actor, actor_type, reason,
  device, GPS, correlation id, source),
- bumps ``WorkOrder.sync_version`` so offline devices detect staleness,
- stamps lifecycle timestamps (started_at / completed_at / cancelled_at ...),
- audit-logs, and
- emits outbox events for externally-relevant statuses.

Legacy service paths (send/link/cancel/submit) predate the state machine and
keep their existing guards; they call :func:`record` (non-enforcing) so history
and sync_version stay correct without changing observable behavior. New
surfaces (/module/v1, /sync/v1) MUST use :func:`transition` (enforcing).
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.models.integration import WorkOrderTransition
from app.models.operations import WorkOrder
from app.services import audit_service

STATUSES = {
    "draft", "proposed", "pending_approval", "approved", "scheduled", "assigned",
    "sent", "in_progress", "paused", "blocked", "submitted", "completed",
    "cancelled", "rejected",
}

TERMINAL_STATUSES = {"completed", "cancelled", "rejected"}

# `sent` is the legacy "completion link delivered to the worker" state and sits
# between assignment and execution. `submitted` is "worker evidence received,
# pending review"; `completed` is the explicit closure that Open Roots consumes.
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"proposed", "pending_approval", "approved", "scheduled", "assigned", "sent", "cancelled"},
    "proposed": {"pending_approval", "approved", "rejected", "cancelled"},
    "pending_approval": {"approved", "rejected", "cancelled"},
    "approved": {"scheduled", "assigned", "sent", "in_progress", "cancelled"},
    "scheduled": {"assigned", "sent", "in_progress", "cancelled"},
    "assigned": {"sent", "in_progress", "cancelled"},
    "sent": {"in_progress", "submitted", "cancelled"},
    "in_progress": {"paused", "blocked", "submitted", "completed", "cancelled"},
    "paused": {"in_progress", "cancelled"},
    "blocked": {"in_progress", "cancelled"},
    "submitted": {"completed", "in_progress"},
    "completed": set(),
    "cancelled": set(),
    "rejected": set(),
}

# Statuses whose transitions matter outside AgaveField (published via outbox).
_EVENT_FOR_STATUS = {
    "in_progress": "agave.work_order.started",
    "paused": "agave.work_order.paused",
    "blocked": "agave.work_order.blocked",
    "assigned": "agave.work_order.assigned",
    "approved": "agave.work_order.approved",
    "completed": "agave.work_order.completed",
    "cancelled": "agave.work_order.cancelled",
}


class InvalidTransition(Exception):
    def __init__(self, from_status: str, to_status: str):
        self.from_status = from_status
        self.to_status = to_status
        super().__init__(f"Invalid work-order transition: {from_status} -> {to_status}")


def can_transition(from_status: str, to_status: str) -> bool:
    return to_status in ALLOWED_TRANSITIONS.get(from_status, set())


def transition(
    db: Session,
    wo: WorkOrder,
    to_status: str,
    *,
    actor: Optional[str] = None,
    actor_type: str = "user",
    reason: Optional[str] = None,
    device_id: Optional[str] = None,
    gps_latitude: Optional[float] = None,
    gps_longitude: Optional[float] = None,
    correlation_id: Optional[str] = None,
    source: str = "standalone",
) -> WorkOrder:
    """Enforced transition. Raises :class:`InvalidTransition` when disallowed."""
    if to_status not in STATUSES:
        raise InvalidTransition(wo.status, to_status)
    if not can_transition(wo.status, to_status):
        raise InvalidTransition(wo.status, to_status)
    return record(
        db, wo, to_status, actor=actor, actor_type=actor_type, reason=reason,
        device_id=device_id, gps_latitude=gps_latitude, gps_longitude=gps_longitude,
        correlation_id=correlation_id, source=source,
    )


def record(
    db: Session,
    wo: WorkOrder,
    to_status: str,
    *,
    actor: Optional[str] = None,
    actor_type: str = "user",
    reason: Optional[str] = None,
    device_id: Optional[str] = None,
    gps_latitude: Optional[float] = None,
    gps_longitude: Optional[float] = None,
    correlation_id: Optional[str] = None,
    source: str = "standalone",
) -> WorkOrder:
    """Apply + record a status change WITHOUT enforcing the transition map.

    For legacy call sites whose own guards predate the state machine. Same
    bookkeeping as :func:`transition` (history row, sync_version bump,
    timestamps, audit, outbox). A same-status call is a no-op.
    """
    from_status = wo.status
    if from_status == to_status:
        return wo
    now = datetime.utcnow()
    wo.status = to_status
    wo.sync_version = (wo.sync_version or 1) + 1
    if to_status == "in_progress" and wo.started_at is None:
        wo.started_at = now
    elif to_status == "submitted":
        wo.submitted_at = wo.submitted_at or now
    elif to_status == "completed":
        wo.completed_at = now
    elif to_status == "cancelled":
        wo.cancelled_at = now

    db.add(WorkOrderTransition(
        work_order_id=wo.id, organization_id=wo.organization_id,
        from_status=from_status, to_status=to_status,
        actor=actor, actor_type=actor_type, reason=reason,
        device_id=device_id, gps_latitude=gps_latitude, gps_longitude=gps_longitude,
        correlation_id=correlation_id, source=source,
    ))
    audit_service.log(
        db, entity_type="work_order", entity_id=wo.id, action="status_transition",
        old_values={"status": from_status}, new_values={"status": to_status},
        organization_id=wo.organization_id, changed_by=actor, reason=reason,
    )

    event_type = _EVENT_FOR_STATUS.get(to_status)
    if event_type:
        from app.services import event_outbox_service  # local import avoids a cycle

        event_outbox_service.emit(
            db,
            event_type=event_type,
            organization_id=wo.organization_id,
            correlation_id=correlation_id,
            actor={"type": actor_type, "id": actor},
            data={
                "work_order_id": wo.id,
                "work_order_code": wo.work_order_code,
                "from_status": from_status,
                "status": to_status,
                "sync_version": wo.sync_version,
                "source": wo.source,
                "source_module": wo.source_module,
                "source_resource_type": wo.source_resource_type,
                "source_resource_id": wo.source_resource_id,
                "external_workflow_id": wo.external_workflow_id,
            },
        )
    db.flush()
    return wo


def transitions_for(db: Session, work_order_id: int, *, organization_id: int) -> list[WorkOrderTransition]:
    from sqlalchemy import select

    return list(db.execute(
        select(WorkOrderTransition)
        .where(WorkOrderTransition.work_order_id == work_order_id,
               WorkOrderTransition.organization_id == organization_id)
        .order_by(WorkOrderTransition.id.asc())
    ).scalars().all())
