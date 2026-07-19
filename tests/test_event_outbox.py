"""Transactional outbox: emission, signed delivery, retry/backoff, health."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.models.integration import EventOutbox
from app.services import event_outbox_service


@pytest.fixture
def delivery_target(monkeypatch):
    """Configure a fake Open Roots events URL and capture outbound posts."""
    from app.config import settings

    monkeypatch.setattr(settings, "open_roots_events_url", "https://openroots.test/events")
    monkeypatch.setattr(settings, "open_roots_webhook_secret", "hook-secret")
    calls: list[dict] = []

    def fake_post(url, body, headers):
        calls.append({"url": url, "body": body, "headers": headers})
        return (True, "") if not calls[0].get("fail_all") else (False, "HTTP 502")

    monkeypatch.setattr(event_outbox_service, "_post", fake_post)
    return calls


def test_emit_writes_versioned_envelope(db, org_a):
    row = event_outbox_service.emit(
        db, event_type="agave.work_order.created", organization_id=org_a.org_id,
        data={"work_order_id": 1}, correlation_id="corr-1",
    )
    db.commit()
    env = row.payload_json
    assert env["event_type"] == "agave.work_order.created"
    assert env["event_version"] == "1.0"
    assert env["source"] == "agave-field"
    assert env["correlation_id"] == "corr-1"
    assert env["data"] == {"work_order_id": 1}
    assert row.status == "pending"


def test_delivery_signs_and_marks_delivered(db, org_a, delivery_target):
    event_outbox_service.emit(db, event_type="agave.observation.created",
                              organization_id=org_a.org_id, data={"x": 1})
    db.commit()
    summary = event_outbox_service.deliver_pending(db)
    db.commit()
    assert summary["delivered"] == 1
    call = delivery_target[0]
    assert call["headers"]["X-Agave-Signature"].startswith("sha256=")
    # Signature verifies against the exact body bytes.
    assert call["headers"]["X-Agave-Signature"] == event_outbox_service.sign_payload(
        call["body"], "hook-secret")
    row = db.query(EventOutbox).one()
    assert row.status == "delivered" and row.delivered_at is not None


def test_delivery_noop_without_url(db, org_a):
    event_outbox_service.emit(db, event_type="agave.work_order.started",
                              organization_id=org_a.org_id, data={})
    db.commit()
    summary = event_outbox_service.deliver_pending(db)
    assert summary["delivered"] == 0 and "skipped" in summary
    assert db.query(EventOutbox).one().status == "pending"


def test_delivery_retries_with_backoff_then_fails(db, org_a, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "open_roots_events_url", "https://openroots.test/events")
    monkeypatch.setattr(settings, "outbox_max_attempts", 2)
    monkeypatch.setattr(event_outbox_service, "_post", lambda *a: (False, "HTTP 502"))

    event_outbox_service.emit(db, event_type="agave.work_order.completed",
                              organization_id=org_a.org_id, data={})
    db.commit()

    event_outbox_service.deliver_pending(db)
    row = db.query(EventOutbox).one()
    assert row.status == "pending" and row.attempts == 1
    assert row.next_attempt_at > datetime.utcnow()
    assert row.last_error == "HTTP 502"

    # Not due yet -> skipped.
    assert event_outbox_service.deliver_pending(db)["attempted"] == 0
    # Force due -> final attempt -> failed (replayable by an operator).
    row.next_attempt_at = datetime.utcnow() - timedelta(minutes=1)
    db.flush()
    event_outbox_service.deliver_pending(db)
    assert row.status == "failed" and row.attempts == 2


def test_outbox_health_counts(db, org_a):
    event_outbox_service.emit(db, event_type="agave.work_order.created",
                              organization_id=org_a.org_id, data={})
    db.commit()
    health = event_outbox_service.outbox_health(db)
    assert health["pending"] == 1 and health["failed"] == 0
