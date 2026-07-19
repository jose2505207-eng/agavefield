"""Pydantic contracts for the Open Roots module surface (/module/v1) and the
device sync protocol (/sync/v1).

These shapes are published contracts (see contracts/): change them by adding
optional fields or bumping the API version, never by mutating meaning.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.models.ops_schemas import SubmitPayload


# --------------------------------------------------------------------------- #
# /module/v1 — context mapping
# --------------------------------------------------------------------------- #
class WorkspaceMapRequest(BaseModel):
    external_organization_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    metadata: Optional[dict] = None


class ProjectMapRequest(BaseModel):
    external_project_id: str = Field(min_length=1, max_length=64)
    external_organization_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    metadata: Optional[dict] = None


class FieldMapRequest(BaseModel):
    external_field_id: str = Field(min_length=1, max_length=64)
    external_organization_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    municipality: Optional[str] = None
    state: Optional[str] = None
    boundary_geojson: Optional[dict] = None
    metadata: Optional[dict] = None


# --------------------------------------------------------------------------- #
# /module/v1 — approved intervention -> idempotent work order
# --------------------------------------------------------------------------- #
class InterventionItem(BaseModel):
    activity_id: Optional[int] = None  # local catalog id when known
    instructions: Optional[str] = None
    planned_surface_area_value: Optional[float] = None
    planned_surface_area_unit: Optional[str] = None


class InterventionRequest(BaseModel):
    """Normalized intervention request (the Keyline→Open Roots→AgaveField
    contract). AgaveField never sees Keyline internals — only these fields."""

    source_module: str = Field(min_length=1, max_length=64)
    source_resource_type: str = Field(min_length=1, max_length=64)
    source_resource_id: str = Field(min_length=1, max_length=64)
    external_workflow_id: str = Field(min_length=1, max_length=64)
    external_organization_id: str = Field(min_length=1, max_length=64)
    external_project_id: Optional[str] = None
    external_field_id: Optional[str] = None
    title: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    intervention_type: Optional[str] = None
    geometry: Optional[dict] = None
    priority: Optional[str] = None
    instructions: Optional[str] = None
    evidence_links: list[str] = Field(default_factory=list)
    source_artifact_links: list[str] = Field(default_factory=list)
    constraints: Optional[dict] = None
    warnings: list[str] = Field(default_factory=list)
    requested_schedule: Optional[dict] = None
    required_review: bool = True
    items: list[InterventionItem] = Field(default_factory=list)
    correlation_id: Optional[str] = None


class ModuleWorkOrderOut(BaseModel):
    work_order_id: int
    work_order_code: str
    title: str
    status: str
    sync_version: int
    source: str
    source_module: Optional[str] = None
    source_resource_type: Optional[str] = None
    source_resource_id: Optional[str] = None
    external_workflow_id: Optional[str] = None
    created_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    idempotent_replay: bool = False


class TransitionRequest(BaseModel):
    reason: Optional[str] = None
    actor: Optional[str] = None
    correlation_id: Optional[str] = None


# --------------------------------------------------------------------------- #
# /sync/v1 — offline device sync
# --------------------------------------------------------------------------- #
class SyncPullRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    tokens: list[str] = Field(default_factory=list, max_length=25)


class SyncMutationIn(BaseModel):
    mutation_id: str = Field(min_length=8, max_length=64)  # client-generated UUID
    token: str = Field(min_length=8)  # work-order completion token (authorizes the mutation)
    operation: str  # work_order.start | observation.create | work_order.complete
    payload: Optional[dict] = None
    base_version: Optional[int] = None
    client_timestamp: Optional[datetime] = None


class SyncPushRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=64)
    client_id: Optional[str] = None
    mutations: list[SyncMutationIn] = Field(default_factory=list, max_length=50)


class SyncMutationResult(BaseModel):
    mutation_id: str
    status: str  # applied | duplicate | conflict | error
    server_version: Optional[int] = None
    canonical_record: Optional[dict] = None
    conflict: Optional[dict] = None
    error: Optional[str] = None
    result: Optional[dict] = None


class SyncPushResponse(BaseModel):
    device_id: str
    results: list[SyncMutationResult]
    server_time: datetime


class SyncObservationPayload(SubmitPayload):
    """observation.create payload: the proven completion-submit shape plus the
    device claims sync adds."""

    observed_at: Optional[datetime] = None
    observation_type: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    accuracy_meters: Optional[float] = None
    extra: Optional[dict[str, Any]] = None
