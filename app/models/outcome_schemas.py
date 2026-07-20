"""Pydantic schemas for the Field Outcomes & Learning module."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class OutcomeSpecCreate(BaseModel):
    metric: str = Field(min_length=1, max_length=120)
    unit: Optional[str] = None
    measurement_method: Optional[str] = None
    baseline_value: Optional[float] = None
    baseline_captured_at: Optional[datetime] = None
    expected_value: Optional[float] = None
    acceptable_min: Optional[float] = None
    acceptable_max: Optional[float] = None
    follow_up_date: Optional[datetime] = None
    responsible_person: Optional[str] = None
    responsible_assignee_id: Optional[int] = None
    notes: Optional[str] = None


class OutcomeSpecUpdate(BaseModel):
    metric: Optional[str] = None
    unit: Optional[str] = None
    measurement_method: Optional[str] = None
    baseline_value: Optional[float] = None
    baseline_captured_at: Optional[datetime] = None
    expected_value: Optional[float] = None
    acceptable_min: Optional[float] = None
    acceptable_max: Optional[float] = None
    follow_up_date: Optional[datetime] = None
    responsible_person: Optional[str] = None
    responsible_assignee_id: Optional[int] = None
    notes: Optional[str] = None


class OutcomeSpecRead(BaseModel):
    id: int
    work_order_id: int
    metric: str
    unit: Optional[str] = None
    measurement_method: Optional[str] = None
    baseline_value: Optional[float] = None
    baseline_captured_at: Optional[datetime] = None
    expected_value: Optional[float] = None
    acceptable_min: Optional[float] = None
    acceptable_max: Optional[float] = None
    follow_up_date: Optional[datetime] = None
    responsible_person: Optional[str] = None
    responsible_assignee_id: Optional[int] = None
    notes: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class OutcomeMeasurementRecord(BaseModel):
    measured_value: float
    measured_unit: Optional[str] = None
    measured_at: Optional[datetime] = None
    recorded_by: Optional[str] = None
    gps_latitude: Optional[float] = None
    gps_longitude: Optional[float] = None
    notes: Optional[str] = None


class OutcomeObservationRead(BaseModel):
    id: int
    outcome_spec_id: int
    work_order_id: int
    status: str
    is_overdue: bool = False
    due_date: Optional[datetime] = None
    metric: str
    unit: Optional[str] = None
    baseline_value: Optional[float] = None
    expected_value: Optional[float] = None
    acceptable_min: Optional[float] = None
    acceptable_max: Optional[float] = None
    responsible_person: Optional[str] = None
    measured_value: Optional[float] = None
    measured_unit: Optional[str] = None
    measured_at: Optional[datetime] = None
    recorded_by: Optional[str] = None
    delta_vs_baseline: Optional[float] = None
    result: Optional[str] = None
    gps_latitude: Optional[float] = None
    gps_longitude: Optional[float] = None
    notes: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}
