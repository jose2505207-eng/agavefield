"""Phase 1 tenancy: org isolation for the review queue, review decisions,
revision reads, and timeline reads (org_a vs org_b)."""
from __future__ import annotations

from datetime import datetime

from app.models.operations import AuditLog, ExecutionRecord, Review, TimelineEvent
from tests.test_review_timeline import seed_submission


def test_review_queue_is_org_isolated(client, org_a, org_b, db):
    sa = seed_submission(db, org_a.org_id, note="A work")
    sb = seed_submission(db, org_b.org_id, note="B work")

    ids_a = [e["id"] for e in client.get("/api/review-queue", headers=org_a.headers).json()]
    ids_b = [e["id"] for e in client.get("/api/review-queue", headers=org_b.headers).json()]
    assert sa.er_id in ids_a and sb.er_id not in ids_a
    assert sb.er_id in ids_b and sa.er_id not in ids_b


def test_review_requires_auth(client):
    assert client.get("/api/review-queue").status_code == 401
    assert client.get("/api/timeline").status_code == 401


def test_cross_org_detail_by_id_is_404(client, org_a, org_b, db):
    sa = seed_submission(db, org_a.org_id)
    # Another tenant's execution id must look nonexistent — never 403.
    r = client.get(f"/api/review/{sa.er_id}/revisions", headers=org_b.headers)
    assert r.status_code == 404
    # Same-org caller still resolves it.
    assert client.get(f"/api/review/{sa.er_id}/revisions",
                      headers=org_a.headers).status_code == 200
    # Nonexistent id is indistinguishable.
    assert client.get("/api/review/999999/revisions",
                      headers=org_b.headers).status_code == 404


def test_cross_org_review_mutation_is_404(client, org_a, org_b, db):
    sa = seed_submission(db, org_a.org_id)
    for action in ("approve", "reject", "request-correction"):
        r = client.post(f"/api/review/{sa.er_id}/{action}", headers=org_b.headers,
                        json={"reviewer_name": "Mallory"})
        assert r.status_code == 404, action
    # The record was not touched by the cross-org attempts.
    db.expire_all()
    er = db.get(ExecutionRecord, sa.er_id)
    assert er.compliance_status == "pending_review"
    assert db.query(Review).filter(Review.execution_record_id == sa.er_id).count() == 0


def test_review_rows_land_in_callers_org(client, org_a, org_b, db):
    sa = seed_submission(db, org_a.org_id)
    r = client.post(f"/api/review/{sa.er_id}/approve", headers=org_a.headers,
                    json={"reviewer_name": "Ana"}).json()
    db.expire_all()
    review = db.get(Review, r["review_id"])
    assert review.organization_id == org_a.org_id
    # The decision's timeline event inherits the execution's org.
    ev = db.query(TimelineEvent).filter(
        TimelineEvent.event_type == "activity_approved",
        TimelineEvent.related_execution_record_id == sa.er_id).one()
    assert ev.organization_id == org_a.org_id
    # Audit attribution: org + acting user from the tenant context.
    entry = db.query(AuditLog).filter(
        AuditLog.entity_type == "execution_record", AuditLog.entity_id == sa.er_id,
        AuditLog.action == "approve").one()
    assert entry.organization_id == org_a.org_id
    assert entry.changed_by == org_a.username
    assert entry.changed_by_user_id == org_a.user_id
    # And org_b never sees it — neither the event nor the audit trail.
    assert client.get("/api/timeline", headers=org_b.headers).json() == []
    assert client.get(f"/api/audit/execution_record/{sa.er_id}",
                      headers=org_b.headers).json() == []


def test_timeline_is_org_isolated(client, org_a, org_b, db):
    seed_submission(db, org_a.org_id, lot_id=1)
    # Org B has events on the SAME lot id (ids are per-tenant meaningless).
    db.add(TimelineEvent(entity_type="lot", entity_id=1, event_type="b_only_event",
                         title="B only", event_datetime=datetime.utcnow(),
                         organization_id=org_b.org_id))
    db.commit()

    types_a = {e["event_type"]
               for e in client.get("/api/lots/1/timeline", headers=org_a.headers).json()}
    types_b = {e["event_type"]
               for e in client.get("/api/lots/1/timeline", headers=org_b.headers).json()}
    assert "work_order_created" in types_a and "b_only_event" not in types_a
    assert types_b == {"b_only_event"}
    # Global feed is isolated too (entity_type filter path included).
    global_b = client.get("/api/timeline?entity_type=lot", headers=org_b.headers).json()
    assert {e["event_type"] for e in global_b} == {"b_only_event"}
