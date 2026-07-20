"""Pydantic schemas for the multi-crop layer (crops, varieties, plantings)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class TrackingLevel(str, Enum):
    field = "field"
    lot = "lot"
    zone = "zone"
    row = "row"
    plant = "plant"
    batch = "batch"


class PlantingStatus(str, Enum):
    planned = "planned"
    active = "active"
    dormant = "dormant"
    harvested = "harvested"
    closed = "closed"


# --------------------------------------------------------------------------- #
# Crop definitions
# --------------------------------------------------------------------------- #
class CropCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    common_name: str = Field(min_length=1, max_length=255)
    scientific_name: Optional[str] = None
    description: Optional[str] = None
    default_tracking_level: TrackingLevel = TrackingLevel.lot
    created_by: Optional[str] = None


class CropUpdate(BaseModel):
    common_name: Optional[str] = None
    scientific_name: Optional[str] = None
    description: Optional[str] = None
    default_tracking_level: Optional[TrackingLevel] = None
    active: Optional[bool] = None


class CropRead(BaseModel):
    id: int
    code: str
    common_name: str
    scientific_name: Optional[str] = None
    description: Optional[str] = None
    default_tracking_level: str
    active: bool
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


# --------------------------------------------------------------------------- #
# Crop varieties
# --------------------------------------------------------------------------- #
class VarietyCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
    metadata_json: Optional[dict] = None


class VarietyRead(BaseModel):
    id: int
    crop_id: int
    code: str
    name: str
    description: Optional[str] = None
    active: bool
    metadata_json: Optional[dict] = None
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


# --------------------------------------------------------------------------- #
# Plantings
# --------------------------------------------------------------------------- #
class PlantingCreate(BaseModel):
    planting_code: Optional[str] = None  # generated when omitted
    crop_id: int
    variety_id: Optional[int] = None
    farm_id: Optional[int] = None
    lot_id: Optional[int] = None
    season_id: Optional[int] = None
    planted_at: Optional[datetime] = None
    status: PlantingStatus = PlantingStatus.active
    tracking_level: Optional[TrackingLevel] = None  # defaults to the crop's level
    estimated_age_months: Optional[int] = None
    notes: Optional[str] = None
    metadata_json: Optional[dict] = None
    created_by: Optional[str] = None


class PlantingUpdate(BaseModel):
    variety_id: Optional[int] = None
    farm_id: Optional[int] = None
    lot_id: Optional[int] = None
    season_id: Optional[int] = None
    planted_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    status: Optional[PlantingStatus] = None
    tracking_level: Optional[TrackingLevel] = None
    estimated_age_months: Optional[int] = None
    notes: Optional[str] = None
    metadata_json: Optional[dict] = None


class PlantingRead(BaseModel):
    id: int
    planting_code: str
    organization_id: Optional[int] = None
    crop_id: int
    variety_id: Optional[int] = None
    farm_id: Optional[int] = None
    lot_id: Optional[int] = None
    season_id: Optional[int] = None
    planted_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    status: str
    tracking_level: str
    estimated_age_months: Optional[int] = None
    notes: Optional[str] = None
    created_at: Optional[datetime] = None
    # Denormalized labels for the UI (filled by the service; no extra round-trips).
    crop_code: Optional[str] = None
    crop_common_name: Optional[str] = None
    variety_code: Optional[str] = None
    variety_name: Optional[str] = None

    model_config = {"from_attributes": True}
