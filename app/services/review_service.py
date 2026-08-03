"""Review queue + reviewer decisions.

A reviewer approves / rejects / requests correction on a submitted
ExecutionRecord. The submitted record is NEVER overwritten — a `Review` row
captures the decision, reviewer identity, notes, and timestamp. Corrections
flag the record; the worker's re-submission forms a revision chain via
ExecutionRecord.is_revision_of_id (set in execution_service).

Tenancy (Phase 1): every read filters by the caller's ``organization_id`` and
every row created here (Review, TimelineEvent) inherits the execution's org.
Cross-org execution ids resolve to ``None`` so the API answers 404 —
indistinguishable from a nonexistent record.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.operations import (
    ExecutionRecord,
    Review,
    TimelineEvent,
    WorkOrder,
    WorkOrderItem,
)
from app.services import audit_service, timeline_service, work_order_state

logger = logging.getLogger("agave.review")

_OPEN = ("pending_review", "needs_correction")


def _get_execution(db: Session, execution_id: int, *, organization_id: int) -> Optional[ExecutionRecord]:
    """Org-checked pk lookup: a cross-org id looks nonexistent (None → 404)."""
    er = db.get(ExecutionRecord, execution_id)
    if er is None or er.organization_id != organization_id:
        return None
    return er


def review_queue(
    db: Session,
    *,
    organization_id: int,
    limit: int = 200,
    wo_ids: Optional[list] = None,
) -> list[ExecutionRecord]:
    stmt = select(ExecutionRecord).where(
        ExecutionRecord.compliance_status.in_(_OPEN),
        ExecutionRecord.organization_id == organization_id,
    )
    # Data-scope filtering (separate from — and in addition to — org isolation):
    # ``wo_ids is None`` means org-wide visibility (machine / org-scope member);
    # a list narrows the queue to the work orders the caller's data_scope allows
    # (possibly empty).
    if wo_ids is not None:
        stmt = stmt.where(ExecutionRecord.work_order_id.in_(wo_ids))
    rows = list(
        db.execute(
            stmt.order_by(ExecutionRecord.submitted_at.desc()).limit(limit)
        )
        .scalars()
        .all()
    )
    # Decorate with the parent's human-facing code (read-only, not persisted) so
    # the queue can show "WO-2026-0002" instead of a raw pk.
    codes: dict[int, Optional[str]] = {}
    for er in rows:
        if er.work_order_id not in codes:
            wo = db.get(WorkOrder, er.work_order_id)
            codes[er.work_order_id] = wo.work_order_code if wo else None
        er.work_order_code = codes[er.work_order_id]
    return rows


def _timeline_for_execution(db: Session, er: ExecutionRecord, event_type: str, title: str,
                            reviewer: Optional[str]) -> None:
    wo = db.get(WorkOrder, er.work_order_id)
    entity_type, entity_id = timeline_service.entity_for_work_order(wo)
    if not entity_id:
        return
    db.add(TimelineEvent(
        entity_type=entity_type, entity_id=entity_id,
        event_type=event_type, title=title, event_datetime=datetime.utcnow(),
        related_work_order_id=er.work_order_id, related_execution_record_id=er.id,
        related_activity_id=er.activity_id, carbon_kgco2e=er.actual_carbon_kgco2e,
        created_by=reviewer,
        organization_id=er.organization_id,
    ))


# Reviewer decision on an item -> the parent work order's derived status. The
# work order is only closed once EVERY item has been approved; any outstanding
# correction reopens it so the worker's link flow can resubmit.
def _sync_work_order_status(db: Session, er: ExecutionRecord, actor: Optional[str]) -> Optional[str]:
    """Propagate item-level review outcomes onto the parent WorkOrder.

    Without this the order stayed on ``submitted`` forever after approval, so
    the work-order list and the dashboard's approved counter never moved.
    Transitions go through the state machine (history row + sync_version bump)
    and are skipped when the map disallows them, so an already-closed or
    cancelled order is never re-opened.
    """
    wo = db.get(WorkOrder, er.work_order_id)
    if wo is None:
        return None
    items = list(
        db.execute(
            select(WorkOrderItem).where(WorkOrderItem.work_order_id == wo.id)
        ).scalars().all()
    )
    if not items:
        return None
    statuses = {i.status for i in items}
    if statuses == {"approved"}:
        target = "completed"
    elif "needs_correction" in statuses:
        target = "in_progress"  # reopened: the worker must resubmit
    else:
        return None  # still partly under review (or rejected) — leave as-is
    if wo.status == target or not work_order_state.can_transition(wo.status, target):
        return None
    work_order_state.record(db, wo, target, actor=actor, source="standalone")
    return target


def _decide(
    db: Session,
    execution_id: int,
    *,
    organization_id: int,
    review_status: str,
    compliance_status: str,
    item_status: str,
    timeline_event: Optional[str],
    timeline_title: str,
    reviewer_name: Optional[str],
    reviewer_id: Optional[int],
    reviewer_notes: Optional[str],
    changed_by: Optional[str] = None,
    changed_by_user_id: Optional[int] = None,
    correction_requested: bool = False,
    correction_due_date: Optional[datetime] = None,
) -> Optional[dict]:
    er = _get_execution(db, execution_id, organization_id=organization_id)
    if not er:
        return None

    review = Review(
        execution_record_id=er.id, review_status=review_status,
        reviewer_id=reviewer_id, reviewer_name=reviewer_name, reviewer_notes=reviewer_notes,
        correction_requested=correction_requested, correction_due_date=correction_due_date,
        reviewed_at=datetime.utcnow(),
        organization_id=er.organization_id,
    )
    db.add(review)

    # Update derived state only — never the submitted execution data itself.
    er.compliance_status = compliance_status
    item = db.get(WorkOrderItem, er.work_order_item_id)
    if item:
        item.status = item_status

    action = {"approve": "approve", "reject": "reject",
              "needs_correction": "request_correction"}[
        "approve" if review_status == "approved" else
        "reject" if review_status == "rejected" else "needs_correction"]
    db.flush()
    audit_service.log(db, entity_type="execution_record", entity_id=er.id, action=action,
                      new_values={"review_status": review_status,
                                  "compliance_status": compliance_status},
                      organization_id=er.organization_id,
                      changed_by=changed_by or reviewer_name,
                      changed_by_user_id=changed_by_user_id,
                      reason=reviewer_notes)
    if timeline_event:
        _timeline_for_execution(db, er, timeline_event, timeline_title, reviewer_name)
    # The reviewer's decision must reach the work order itself, not just the
    # execution record — the work-order list and dashboard read WorkOrder.status.
    wo_status = _sync_work_order_status(db, er, changed_by or reviewer_name)
    db.flush()
    return {"execution_record_id": er.id, "review_id": review.id,
            "compliance_status": er.compliance_status, "review_status": review_status,
            "work_order_id": er.work_order_id, "work_order_status": wo_status}


def approve(db, execution_id, *, organization_id: int, reviewer_name=None, reviewer_id=None,
            reviewer_notes=None, changed_by=None, changed_by_user_id=None):
    result = _decide(db, execution_id, organization_id=organization_id,
                     review_status="approved", compliance_status="compliant",
                     item_status="approved", timeline_event="activity_approved",
                     timeline_title="Activity approved", reviewer_name=reviewer_name,
                     reviewer_id=reviewer_id, reviewer_notes=reviewer_notes,
                     changed_by=changed_by, changed_by_user_id=changed_by_user_id)
    # Field Outcomes & Learning: approving the work schedules its follow-up
    # measurement (idempotent; a no-op when the work order has no outcome spec).
    if result:
        from app.services import outcome_service

        er = _get_execution(db, execution_id, organization_id=organization_id)
        if er:
            obs = outcome_service.ensure_observation_for_work_order(
                db, er.work_order_id, organization_id=organization_id,
                actor=changed_by or reviewer_name,
            )
            if obs is not None:
                result["outcome_observation_id"] = obs.id
    return result


def reject(db, execution_id, *, organization_id: int, reviewer_name=None, reviewer_id=None,
           reviewer_notes=None, changed_by=None, changed_by_user_id=None):
    return _decide(db, execution_id, organization_id=organization_id,
                   review_status="rejected", compliance_status="non_compliant",
                   item_status="rejected", timeline_event="activity_rejected",
                   timeline_title="Activity rejected",
                   reviewer_name=reviewer_name, reviewer_id=reviewer_id,
                   reviewer_notes=reviewer_notes,
                   changed_by=changed_by, changed_by_user_id=changed_by_user_id)


def request_correction(db, execution_id, *, organization_id: int, reviewer_name=None,
                       reviewer_id=None, reviewer_notes=None, correction_due_date=None,
                       notify=False, changed_by=None, changed_by_user_id=None):
    result = _decide(db, execution_id, organization_id=organization_id,
                     review_status="needs_correction",
                     compliance_status="needs_correction", item_status="needs_correction",
                     timeline_event="correction_requested", timeline_title="Correction requested",
                     reviewer_name=reviewer_name, reviewer_id=reviewer_id,
                     reviewer_notes=reviewer_notes, correction_requested=True,
                     correction_due_date=correction_due_date,
                     changed_by=changed_by, changed_by_user_id=changed_by_user_id)
    # Opt-in: re-email the assignee a FRESH completion link so they can resubmit.
    # Off by default so the original token keeps working for the existing flow.
    if result and notify:
        from app.services import work_order_service

        er = _get_execution(db, execution_id, organization_id=organization_id)
        if er:
            result["notification"] = work_order_service.notify_correction(
                db, er.work_order_id, reviewer_notes=reviewer_notes,
                actor=changed_by or reviewer_name,
                organization_id=er.organization_id,  # parent row's org
                actor_user_id=changed_by_user_id,
            )
    return result


def revision_history(db: Session, execution_id: int, *, organization_id: int) -> Optional[list[ExecutionRecord]]:
    """Walk the is_revision_of chain (oldest → newest) for an execution.

    Returns ``None`` (→ 404) when the root record does not exist in the
    caller's org. Chain members are org-checked too (defense-in-depth; a chain
    never legitimately crosses orgs)."""
    er = _get_execution(db, execution_id, organization_id=organization_id)
    if not er:
        return None
    chain = [er]
    cur = er
    while cur.is_revision_of_id:
        prev = _get_execution(db, cur.is_revision_of_id, organization_id=organization_id)
        if not prev:
            break
        chain.append(prev)
        cur = prev
    return list(reversed(chain))
