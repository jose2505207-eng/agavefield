"""Shared multi-crop models (crop identity + planting / crop-cycle context).

Phase 1 of the multi-crop migration (docs/architecture/multi-crop-migration.md).
These models make the crop-neutral operations layer explicitly crop-aware
WITHOUT touching the legacy agave-specific tables: ``agave_passports``,
``AgavePassport``, ``agave_passport_id`` and ``Lot.crop_type`` all stay exactly
as they are. New business logic reads crop identity from ``Planting.crop_id``,
never from ``AgavePassport`` and never from the (now deprecated for logic)
``Lot.crop_type`` free-form string.

A lot may have several plantings over its life (rotation) or at once
(intercropping) — a planting, not a lot, is the crop-cycle unit that work
orders attach to.

Portable SQLAlchemy types only (PostgreSQL + SQLite); no PostGIS.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db import Base
from app.models.database import TimestampMixin

# Controlled vocabularies (stored as strings for DB portability; validated in
# the Pydantic layer). A crop's granularity of record-keeping.
TRACKING_LEVELS = ("field", "lot", "zone", "row", "plant", "batch")
PLANTING_STATUSES = ("planned", "active", "dormant", "harvested", "closed")
# A planting these two states may still receive new work orders.
PLANTING_OPEN_STATUSES = ("planned", "active")


class CropDefinition(Base, TimestampMixin):
    """A crop the platform can manage (agave, maize, ...).

    Org-neutral catalog: crop definitions are shared identity, not tenant data
    (an org's *plantings* are tenant-scoped). ``code`` is the stable slug used
    by logic and packs; deactivate rather than delete once referenced.
    """

    __tablename__ = "crop_definitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    common_name: Mapped[str] = mapped_column(String(255))
    scientific_name: Mapped[Optional[str]] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)
    # field | lot | zone | row | plant | batch
    default_tracking_level: Mapped[str] = mapped_column(String(16), default="lot")
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(128))


class CropVariety(Base, TimestampMixin):
    """A variety / cultivar of a crop (e.g. agave 'azul'). Unique per crop+code."""

    __tablename__ = "crop_varieties"
    __table_args__ = (
        UniqueConstraint("crop_id", "code", name="uq_crop_variety_crop_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    crop_id: Mapped[int] = mapped_column(ForeignKey("crop_definitions.id"), index=True)
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    metadata_json: Mapped[Optional[dict]] = mapped_column(JSON)


class Planting(Base, TimestampMixin):
    """A crop-cycle instance: this crop, on this lot/field, for this cycle.

    The tenant-scoped, crop-aware unit that work orders attach to. Legacy work
    orders keep their lot/field/season/passport links untouched; ``planting_id``
    is additive and optional.
    """

    __tablename__ = "plantings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    planting_code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    organization_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("organizations.id"), index=True
    )
    farm_id: Mapped[Optional[int]] = mapped_column(ForeignKey("farms.id"), index=True)
    lot_id: Mapped[Optional[int]] = mapped_column(ForeignKey("lots.id"), index=True)
    crop_id: Mapped[int] = mapped_column(ForeignKey("crop_definitions.id"), index=True)
    variety_id: Mapped[Optional[int]] = mapped_column(ForeignKey("crop_varieties.id"))
    season_id: Mapped[Optional[int]] = mapped_column(ForeignKey("seasons.id"))
    planted_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    # planned | active | dormant | harvested | closed
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    # field | lot | zone | row | plant | batch
    tracking_level: Mapped[str] = mapped_column(String(16), default="lot")
    # Compatibility snapshot copied from Lot at backfill; not the source of truth.
    estimated_age_months: Mapped[Optional[int]] = mapped_column(Integer)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    metadata_json: Mapped[Optional[dict]] = mapped_column(JSON)
    created_by: Mapped[Optional[str]] = mapped_column(String(128))
