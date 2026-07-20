"""Field Outcomes & Learning service.

The learning loop:
1. A work order optionally gets a ``WorkOrderOutcomeSpec`` (baseline, expected,
   metric/unit, method, acceptable range, follow-up date, verifier).
2. When the work is approved, ``ensure_observation_for_work_order`` creates ONE
   ``OutcomeObservation`` (idempotent), snapshotting the spec's targets.
3. The agronomist records the measured value; ``record_measurement`` compares it
   to the baseline (delta) and the acceptable range (met / not_met /
   inconclusive) — the evidence of what happened *because* of the work.

Tenancy: every function takes a required keyword-only ``organization_id``; reads
filter by it and by-id lookups verify it (cross-org → None → 404). Every
mutation is audit-logged.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.operations import WorkOrder
from app.models.outcomes import OutcomeObservation, WorkOrderOutcomeSpec
from app.services import audit_service

logger = logging.getLogger("agave.outcomes")


class OutcomeError(Exception):
    """Client-fixable outcome problem (route answers 400)."""


# --------------------------------------------------------------------------- #
# Comparison logic
# --------------------------------------------------------------------------- #
def evaluate(measured: float, *, baseline: Optional[float],
             acceptable_min: Optional[float], acceptable_max: Optional[float]
             ) -> tuple[Optional[float], str]:
    """Return (delta_vs_baseline, result).

    result is 'met'/'not_met' when an acceptable range is defined, else
    'inconclusive' (a value was recorded but there is no threshold to judge it).
    """
    delta = None if baseline is None else measured - baseline
    if acceptable_min is None and acceptable_max is None:
        return delta, "inconclusive"
    within = ((acceptable_min is None or measured >= acceptable_min)
              and (acceptable_max is None or measured <= acceptable_max))
    return delta, "met" if within else "not_met"


# --------------------------------------------------------------------------- #
# Spec CRUD (one spec per work order)
# --------------------------------------------------------------------------- #
def _get_wo(db: Session, work_order_id: int, organization_id: int) -> Optional[WorkOrder]:
    wo = db.get(WorkOrder, work_order_id)
    if wo is None or wo.organization_id != organization_id or wo.deleted_at is not None:
        return None
    return wo


def get_spec(db: Session, work_order_id: int, *, organization_id: int
             ) -> Optional[WorkOrderOutcomeSpec]:
    spec = db.execute(
        select(WorkOrderOutcomeSpec).where(
            WorkOrderOutcomeSpec.work_order_id == work_order_id,
            WorkOrderOutcomeSpec.organization_id == organization_id,
        )
    ).scalars().first()
    return spec


def create_spec(db: Session, work_order_id: int, data: dict, *, organization_id: int,
                actor: Optional[str] = None, actor_user_id: Optional[int] = None
                ) -> WorkOrderOutcomeSpec:
    if _get_wo(db, work_order_id, organization_id) is None:
        raise OutcomeError("Work order not found")
    if get_spec(db, work_order_id, organization_id=organization_id) is not None:
        raise OutcomeError("This work order already has an outcome spec; update it instead")
    data = dict(data)
    data.pop("organization_id", None)
    if not data.get("metric"):
        raise OutcomeError("metric is required")
    _validate_range(data.get("acceptable_min"), data.get("acceptable_max"))
    spec = WorkOrderOutcomeSpec(
        work_order_id=work_order_id, organization_id=organization_id,
        created_by=actor, **data,
    )
    db.add(spec)
    db.flush()
    audit_service.log(db, entity_type="outcome_spec", entity_id=spec.id, action="create",
                      new_values={"work_order_id": work_order_id, "metric": spec.metric},
                      organization_id=organization_id, changed_by=actor,
                      changed_by_user_id=actor_user_id)
    return spec


def update_spec(db: Session, work_order_id: int, data: dict, *, organization_id: int,
                actor: Optional[str] = None, actor_user_id: Optional[int] = None
                ) -> Optional[WorkOrderOutcomeSpec]:
    spec = get_spec(db, work_order_id, organization_id=organization_id)
    if spec is None:
        return None
    data = dict(data)
    data.pop("organization_id", None)
    new_min = data.get("acceptable_min", spec.acceptable_min)
    new_max = data.get("acceptable_max", spec.acceptable_max)
    _validate_range(new_min, new_max)
    old = {k: getattr(spec, k) for k in data if hasattr(spec, k)}
    for k, v in data.items():
        if v is not None and hasattr(spec, k):
            setattr(spec, k, v)
    db.flush()
    audit_service.log(db, entity_type="outcome_spec", entity_id=spec.id, action="update",
                      old_values=old, new_values=data, organization_id=organization_id,
                      changed_by=actor, changed_by_user_id=actor_user_id)
    return spec


def _validate_range(acceptable_min, acceptable_max) -> None:
    if (acceptable_min is not None and acceptable_max is not None
            and acceptable_min > acceptable_max):
        raise OutcomeError("acceptable_min cannot be greater than acceptable_max")


# --------------------------------------------------------------------------- #
# Auto-create the follow-up observation on approval
# --------------------------------------------------------------------------- #
def ensure_observation_for_work_order(db: Session, work_order_id: int, *,
                                      organization_id: int, actor: Optional[str] = None
                                      ) -> Optional[OutcomeObservation]:
    """Create the follow-up observation for an approved work order.

    Idempotent: does nothing if the WO has no outcome spec, or an observation
    already exists. Called from the review-approve path.
    """
    spec = get_spec(db, work_order_id, organization_id=organization_id)
    if spec is None:
        return None
    existing = db.execute(
        select(OutcomeObservation).where(
            OutcomeObservation.outcome_spec_id == spec.id,
            OutcomeObservation.organization_id == organization_id,
        )
    ).scalars().first()
    if existing is not None:
        return existing
    obs = OutcomeObservation(
        outcome_spec_id=spec.id, work_order_id=work_order_id,
        organization_id=organization_id, status="scheduled",
        due_date=spec.follow_up_date,
        metric=spec.metric, unit=spec.unit,
        baseline_value=spec.baseline_value, expected_value=spec.expected_value,
        acceptable_min=spec.acceptable_min, acceptable_max=spec.acceptable_max,
        responsible_person=spec.responsible_person,
    )
    db.add(obs)
    db.flush()
    audit_service.log(db, entity_type="outcome_observation", entity_id=obs.id,
                      action="scheduled",
                      new_values={"work_order_id": work_order_id, "metric": obs.metric,
                                  "due_date": obs.due_date.isoformat() if obs.due_date else None},
                      organization_id=organization_id, changed_by=actor)
    logger.info("Scheduled outcome follow-up for work order %s (metric=%s)",
                work_order_id, obs.metric)
    return obs


# --------------------------------------------------------------------------- #
# Observation reads + measurement recording
# --------------------------------------------------------------------------- #
def is_overdue(obs: OutcomeObservation, *, now: Optional[datetime] = None) -> bool:
    now = now or datetime.utcnow()
    return obs.status == "scheduled" and obs.due_date is not None and obs.due_date < now


def list_observations(db: Session, *, organization_id: int, status: Optional[str] = None,
                      work_order_id: Optional[int] = None, overdue_only: bool = False,
                      limit: int = 200) -> list[OutcomeObservation]:
    stmt = select(OutcomeObservation).where(
        OutcomeObservation.organization_id == organization_id
    )
    if status:
        stmt = stmt.where(OutcomeObservation.status == status)
    if work_order_id is not None:
        stmt = stmt.where(OutcomeObservation.work_order_id == work_order_id)
    rows = list(db.execute(
        stmt.order_by(OutcomeObservation.due_date.asc().nullslast(),
                      OutcomeObservation.id.desc()).limit(limit)
    ).scalars().all())
    if overdue_only:
        rows = [o for o in rows if is_overdue(o)]
    return rows


def get_observation(db: Session, observation_id: int, *, organization_id: int
                    ) -> Optional[OutcomeObservation]:
    obs = db.get(OutcomeObservation, observation_id)
    if obs is None or obs.organization_id != organization_id:
        return None
    return obs


def record_measurement(db: Session, observation_id: int, data: dict, *, organization_id: int,
                       actor: Optional[str] = None, actor_user_id: Optional[int] = None
                       ) -> Optional[OutcomeObservation]:
    obs = get_observation(db, observation_id, organization_id=organization_id)
    if obs is None:
        return None
    if obs.status == "cancelled":
        raise OutcomeError("This outcome observation was cancelled")
    measured = data.get("measured_value")
    if measured is None:
        raise OutcomeError("measured_value is required")

    delta, result = evaluate(
        measured, baseline=obs.baseline_value,
        acceptable_min=obs.acceptable_min, acceptable_max=obs.acceptable_max,
    )
    obs.measured_value = measured
    obs.measured_unit = data.get("measured_unit") or obs.unit
    obs.measured_at = data.get("measured_at") or datetime.utcnow()
    obs.recorded_by = data.get("recorded_by") or actor
    obs.delta_vs_baseline = delta
    obs.result = result
    obs.gps_latitude = data.get("gps_latitude")
    obs.gps_longitude = data.get("gps_longitude")
    obs.notes = data.get("notes")
    obs.status = "recorded"
    db.flush()
    audit_service.log(db, entity_type="outcome_observation", entity_id=obs.id, action="record",
                      new_values={"measured_value": measured, "result": result,
                                  "delta_vs_baseline": delta},
                      organization_id=organization_id, changed_by=obs.recorded_by,
                      changed_by_user_id=actor_user_id)
    logger.info("Recorded outcome %s: measured=%s result=%s", obs.id, measured, result)
    return obs
