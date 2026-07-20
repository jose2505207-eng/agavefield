"""Field Outcomes & Learning models.

Turns AgaveField from "proof we did the work" into "proof of what happened
because we did the work". A work order may optionally carry ONE
``WorkOrderOutcomeSpec`` (what we intend to measure, the baseline, the expected
result, the acceptable range, who verifies, and when). When the work is
approved, an ``OutcomeObservation`` is created automatically as the follow-up
task; the agronomist later records the measured value, which is compared to the
baseline and the acceptable range.

Snapshot philosophy (consistent with carbon factors): the observation copies the
spec's target values at creation time, so later edits to the spec never rewrite
recorded history.

Portable SQLAlchemy types (PostgreSQL + SQLite); no PostGIS.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.database import TenantScopedMixin, TimestampMixin

# Observation lifecycle. Overdue is DERIVED at read time (scheduled + past due)
# so no background job is required (serverless-safe).
OUTCOME_OBSERVATION_STATUSES = ("scheduled", "recorded", "cancelled")
# Judgement of a recorded measurement against the acceptable range.
OUTCOME_RESULTS = ("met", "not_met", "inconclusive")


class WorkOrderOutcomeSpec(Base, TimestampMixin, TenantScopedMixin):
    """The intended, verifiable outcome of a work order (at most one per WO)."""

    __tablename__ = "work_order_outcome_specs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_order_id: Mapped[int] = mapped_column(
        ForeignKey("work_orders.id"), unique=True, index=True
    )
    metric: Mapped[str] = mapped_column(String(120))            # e.g. soil_moisture, infiltration_rate
    unit: Mapped[Optional[str]] = mapped_column(String(40))     # e.g. %, mm/h, plants/ha
    measurement_method: Mapped[Optional[str]] = mapped_column(Text)

    baseline_value: Mapped[Optional[float]] = mapped_column(Float)
    baseline_captured_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    expected_value: Mapped[Optional[float]] = mapped_column(Float)
    # Acceptable range / threshold (either bound optional → one-sided allowed).
    acceptable_min: Mapped[Optional[float]] = mapped_column(Float)
    acceptable_max: Mapped[Optional[float]] = mapped_column(Float)

    follow_up_date: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # Who verifies the outcome (free-text name and/or a catalog assignee).
    responsible_person: Mapped[Optional[str]] = mapped_column(String(128))
    responsible_assignee_id: Mapped[Optional[int]] = mapped_column(ForeignKey("assignees.id"))
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[Optional[str]] = mapped_column(String(128))


class OutcomeObservation(Base, TimestampMixin, TenantScopedMixin):
    """The follow-up measurement of a work order's outcome.

    Auto-created when the work order is approved; the target values are
    snapshotted from the spec so history is immutable. ``measured_value`` and the
    derived ``result``/``delta_vs_baseline`` are filled when the agronomist
    records the measurement.
    """

    __tablename__ = "outcome_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    outcome_spec_id: Mapped[int] = mapped_column(
        ForeignKey("work_order_outcome_specs.id"), index=True
    )
    work_order_id: Mapped[int] = mapped_column(ForeignKey("work_orders.id"), index=True)

    status: Mapped[str] = mapped_column(String(16), default="scheduled", index=True)
    due_date: Mapped[Optional[datetime]] = mapped_column(DateTime, index=True)

    # Snapshot of the spec's target at creation (history-safe).
    metric: Mapped[str] = mapped_column(String(120))
    unit: Mapped[Optional[str]] = mapped_column(String(40))
    baseline_value: Mapped[Optional[float]] = mapped_column(Float)
    expected_value: Mapped[Optional[float]] = mapped_column(Float)
    acceptable_min: Mapped[Optional[float]] = mapped_column(Float)
    acceptable_max: Mapped[Optional[float]] = mapped_column(Float)
    responsible_person: Mapped[Optional[str]] = mapped_column(String(128))

    # Recorded result.
    measured_value: Mapped[Optional[float]] = mapped_column(Float)
    measured_unit: Mapped[Optional[str]] = mapped_column(String(40))
    measured_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    recorded_by: Mapped[Optional[str]] = mapped_column(String(128))
    delta_vs_baseline: Mapped[Optional[float]] = mapped_column(Float)
    result: Mapped[Optional[str]] = mapped_column(String(16))  # met | not_met | inconclusive
    gps_latitude: Mapped[Optional[float]] = mapped_column(Float)
    gps_longitude: Mapped[Optional[float]] = mapped_column(Float)
    notes: Mapped[Optional[str]] = mapped_column(Text)
