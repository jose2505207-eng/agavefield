"""Transactional event outbox → signed webhook delivery to Open Roots.

``emit`` writes the versioned event envelope in the SAME transaction as the
domain change (so an event exists iff the change committed). ``deliver_pending``
is the retryable delivery step: it POSTs each pending envelope to
``OPEN_ROOTS_EVENTS_URL`` with an HMAC signature header and exponential
backoff. On serverless (Vercel) there is no resident worker — delivery is
triggered by ``POST /module/v1/outbox/deliver`` (cron / Open Roots poke) and is
never in the critical path of field operations: with no URL configured events
simply accumulate as an auditable publish log.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.integration import EventOutbox, ExternalReference

logger = logging.getLogger("agave.outbox")

EVENT_SOURCE = "agave-field"


def _external_org_id(db: Session, organization_id: Optional[int]) -> Optional[str]:
    if organization_id is None:
        return None
    return db.execute(
        select(ExternalReference.external_id).where(
            ExternalReference.provider == "open_roots",
            ExternalReference.resource_type == "organization",
            ExternalReference.local_entity_type == "organization",
            ExternalReference.local_entity_id == organization_id,
        ).limit(1)
    ).scalar_one_or_none()


def emit(
    db: Session,
    *,
    event_type: str,
    organization_id: Optional[int],
    data: dict,
    event_version: str = "1.0",
    correlation_id: Optional[str] = None,
    causation_id: Optional[str] = None,
    actor: Optional[dict] = None,
    project_external_id: Optional[str] = None,
    field_external_id: Optional[str] = None,
) -> EventOutbox:
    """Queue one event inside the caller's transaction. Never raises upward of
    DB errors — an event write failure must fail the whole transaction (that is
    the point of an outbox)."""
    event_id = str(uuid.uuid4())
    now = datetime.utcnow()
    envelope = {
        "event_id": event_id,
        "event_type": event_type,
        "event_version": event_version,
        "occurred_at": now.isoformat() + "Z",
        "source": EVENT_SOURCE,
        "source_version": settings.module_version,
        "installation_id": None,
        "organization_id": _external_org_id(db, organization_id),
        "project_id": project_external_id,
        "field_id": field_external_id,
        "actor": actor or {"type": "service", "id": None},
        "correlation_id": correlation_id or event_id,
        "causation_id": causation_id,
        "data": data,
    }
    row = EventOutbox(
        event_id=event_id,
        event_type=event_type,
        event_version=event_version,
        occurred_at=now,
        organization_id=organization_id,
        correlation_id=envelope["correlation_id"],
        causation_id=causation_id,
        payload_json=envelope,
        status="pending",
        attempts=0,
    )
    db.add(row)
    db.flush()
    return row


def sign_payload(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _post(url: str, body: bytes, headers: dict) -> tuple[bool, str]:
    try:
        import httpx

        resp = httpx.post(url, content=body, headers=headers, timeout=10.0)
        if 200 <= resp.status_code < 300:
            return True, ""
        return False, f"HTTP {resp.status_code}"
    except Exception as exc:  # network failure must never crash the caller
        return False, str(exc)[:500]


def deliver_pending(db: Session, *, limit: int = 25, now: Optional[datetime] = None) -> dict:
    """Attempt delivery of due pending events. Returns a summary dict.

    Backoff: 2^attempts minutes (capped at 60). After ``outbox_max_attempts``
    an event is marked ``failed`` (replayable by an operator via re-queue).
    Without a configured URL this is a no-op (standalone mode).
    """
    url = settings.open_roots_events_url.strip()
    if not url:
        return {"delivered": 0, "failed": 0, "skipped": "no OPEN_ROOTS_EVENTS_URL configured"}
    secret = settings.open_roots_webhook_secret or settings.open_roots_client_secret
    now = now or datetime.utcnow()

    rows = list(db.execute(
        select(EventOutbox)
        .where(EventOutbox.status == "pending")
        .where((EventOutbox.next_attempt_at.is_(None)) | (EventOutbox.next_attempt_at <= now))
        .order_by(EventOutbox.id.asc())
        .limit(limit)
    ).scalars().all())

    delivered = failed = 0
    for row in rows:
        body = json.dumps(row.payload_json, separators=(",", ":"), default=str).encode()
        headers = {
            "Content-Type": "application/json",
            "X-Agave-Event-Id": row.event_id,
            "X-Agave-Event-Type": row.event_type,
            "X-Agave-Delivery-Attempt": str(row.attempts + 1),
        }
        if secret:
            headers["X-Agave-Signature"] = sign_payload(body, secret)
        ok, error = _post(url, body, headers)
        row.attempts += 1
        if ok:
            row.status = "delivered"
            row.delivered_at = datetime.utcnow()
            row.last_error = None
            delivered += 1
        else:
            row.last_error = error
            if row.attempts >= settings.outbox_max_attempts:
                row.status = "failed"
                failed += 1
                logger.error("Outbox event %s failed permanently: %s", row.event_id, error)
            else:
                backoff_minutes = min(2 ** row.attempts, 60)
                row.next_attempt_at = now + timedelta(minutes=backoff_minutes)
    db.flush()
    return {"delivered": delivered, "failed": failed, "attempted": len(rows)}


def outbox_health(db: Session) -> dict:
    from sqlalchemy import func

    counts = dict(db.execute(
        select(EventOutbox.status, func.count()).group_by(EventOutbox.status)
    ).all())
    return {
        "pending": int(counts.get("pending", 0)),
        "delivered": int(counts.get("delivered", 0)),
        "failed": int(counts.get("failed", 0)),
    }
