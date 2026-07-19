"""Open Roots module-integration models (external refs, outbox, sync, transitions).

AgaveField owns this database. Open Roots resources are referenced ONLY through
``external_references`` — their ids are never local primary keys. The event
outbox is transactional (rows are written in the same transaction as the domain
change) and delivered by a signed webhook worker, so publishing can never block
or lose field work. ``sync_mutations`` is the exactly-once ledger for offline
device mutations. ``work_order_transitions`` is the append-only state-change
history required by the work-order state machine.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Float, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db import Base
from app.models.database import TimestampMixin


class ExternalReference(Base, TimestampMixin):
    """Idempotent mapping: an external platform resource -> a local entity.

    Unique per (provider, resource_type, external_id): re-mapping the same
    external resource always resolves to the same local row. ``metadata_json``
    holds the projection payload (name, boundary, ...) — external resources are
    treated as references, never as shared records. ``organization_id`` is the
    LOCAL tenant that owns the mapping (nullable only for the organization
    mapping itself before it exists).
    """

    __tablename__ = "external_references"
    __table_args__ = (
        UniqueConstraint("provider", "resource_type", "external_id",
                         name="uq_external_ref_provider_type_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), default="open_roots", index=True)
    resource_type: Mapped[str] = mapped_column(String(40), index=True)  # organization|project|field|workflow|user|crew
    external_id: Mapped[str] = mapped_column(String(64), index=True)
    local_entity_type: Mapped[str] = mapped_column(String(40))  # organization|farm|work_order|project_ref|...
    local_entity_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    organization_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    metadata_json: Mapped[Optional[dict]] = mapped_column(JSON)


class EventOutbox(Base):
    """Transactional outbox for events published to Open Roots.

    Emission happens inside the domain transaction; delivery is a separate,
    retryable step (signed webhook POST). Rows are never deleted — ``status``
    moves pending -> delivered | failed, preserving an auditable publish log.
    """

    __tablename__ = "event_outbox"
    __table_args__ = (
        Index("ix_event_outbox_status_next_attempt", "status", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    event_version: Mapped[str] = mapped_column(String(8), default="1.0")
    occurred_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    organization_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    correlation_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    causation_id: Mapped[Optional[str]] = mapped_column(String(64))
    payload_json: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending|delivered|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class SyncMutation(Base):
    """Exactly-once ledger for offline device mutations (`/sync/v1/push`).

    ``mutation_id`` is a client-generated UUID; the unique constraint makes
    replays after connectivity loss return the ORIGINAL stored result instead
    of re-applying the operation.
    """

    __tablename__ = "sync_mutations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mutation_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    device_id: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    entity_type: Mapped[str] = mapped_column(String(40))
    operation: Mapped[str] = mapped_column(String(40))
    base_version: Mapped[Optional[int]] = mapped_column(Integer)
    client_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime)
    organization_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    work_order_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)  # applied|duplicate|conflict|error
    result_json: Mapped[Optional[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class WorkOrderTransition(Base):
    """Append-only work-order state-change history (who/when/why/where)."""

    __tablename__ = "work_order_transitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    work_order_id: Mapped[int] = mapped_column(Integer, index=True)
    organization_id: Mapped[int] = mapped_column(Integer, index=True)
    from_status: Mapped[str] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24), index=True)
    actor: Mapped[Optional[str]] = mapped_column(String(128))
    actor_type: Mapped[str] = mapped_column(String(24), default="user")  # user|worker_token|machine|open_roots|device
    reason: Mapped[Optional[str]] = mapped_column(Text)
    device_id: Mapped[Optional[str]] = mapped_column(String(64))
    gps_latitude: Mapped[Optional[float]] = mapped_column(Float)
    gps_longitude: Mapped[Optional[float]] = mapped_column(Float)
    correlation_id: Mapped[Optional[str]] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(24), default="standalone")  # standalone|module|sync
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
