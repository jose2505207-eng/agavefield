"""External-reference mapping: Open Roots resources ↔ local entities.

Open Roots ids are NEVER local primary keys; they live only in
``external_references`` with a uniqueness guarantee per
(provider, resource_type, external_id), which makes every mapping operation
idempotent — re-mapping the same external resource always resolves to the same
local row (metadata projections are refreshed in place).
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.integration import ExternalReference

PROVIDER = "open_roots"


def find(
    db: Session, *, resource_type: str, external_id: str, provider: str = PROVIDER
) -> Optional[ExternalReference]:
    return db.execute(
        select(ExternalReference).where(
            ExternalReference.provider == provider,
            ExternalReference.resource_type == resource_type,
            ExternalReference.external_id == external_id,
        ).limit(1)
    ).scalars().first()


def find_by_local(
    db: Session, *, resource_type: str, local_entity_type: str, local_entity_id: int,
    provider: str = PROVIDER,
) -> Optional[ExternalReference]:
    return db.execute(
        select(ExternalReference).where(
            ExternalReference.provider == provider,
            ExternalReference.resource_type == resource_type,
            ExternalReference.local_entity_type == local_entity_type,
            ExternalReference.local_entity_id == local_entity_id,
        ).limit(1)
    ).scalars().first()


def upsert(
    db: Session,
    *,
    resource_type: str,
    external_id: str,
    local_entity_type: str,
    local_entity_id: Optional[int],
    organization_id: Optional[int],
    metadata: Optional[dict] = None,
    provider: str = PROVIDER,
) -> tuple[ExternalReference, bool]:
    """Idempotently map an external resource. Returns (ref, created).

    An existing mapping keeps its local entity (external ids can never be
    re-pointed to hijack another row); only the metadata projection refreshes.
    """
    ref = find(db, resource_type=resource_type, external_id=external_id, provider=provider)
    if ref is not None:
        if metadata is not None:
            ref.metadata_json = metadata
        db.flush()
        return ref, False
    ref = ExternalReference(
        provider=provider,
        resource_type=resource_type,
        external_id=external_id,
        local_entity_type=local_entity_type,
        local_entity_id=local_entity_id,
        organization_id=organization_id,
        metadata_json=metadata,
    )
    db.add(ref)
    db.flush()
    return ref, True
