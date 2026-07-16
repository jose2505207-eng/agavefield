"""Regression tests for Phase 1 adversarial-verification findings.

1. Privilege escalation via member deactivation: deactivating a membership must
   revoke the user's sessions AND must never fall back to legacy role-template
   permissions (a deactivated worker was previously escalated to org-wide
   engineer permissions through tenant_context's legacy fallback).
2. Cross-tenant label disclosure: planting another org's lot/field id on a
   work order must behave exactly like a nonexistent id — the carbon by-lot /
   by-field reports must never disclose the foreign lot_code / farm name.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.models.database import Farm, Lot
from app.services import auth_service, rbac_service, work_order_service


def _client() -> TestClient:
    return TestClient(app)


def test_member_deactivation_revokes_sessions_and_blocks_fallback(db, org_a):
    c = _client()
    # Admin creates a worker user in org A via the user-management endpoint.
    r = c.post("/api/org/users", headers=org_a.headers, json={
        "username": "worker_w", "password": "worker-pw-123", "role": "worker",
    })
    assert r.status_code == 201
    member_id = r.json()["member_id"]

    worker = auth_service.get_user(db, "worker_w")
    token, _ = auth_service.create_session(db, worker)
    db.commit()
    hdr = {"Authorization": f"Bearer {token}"}
    assert c.get("/api/work-orders", headers=hdr).status_code == 200

    # Deactivate the membership.
    assert c.post(
        f"/api/org/members/{member_id}/deactivate", headers=org_a.headers
    ).status_code == 200

    # The live session is revoked immediately...
    assert c.get("/api/work-orders", headers=hdr).status_code == 401
    # ...and a FRESH login must not resolve a tenant via the legacy fallback
    # (the user has a membership row, just an inactive one -> 403, no
    # role-template escalation).
    r = c.post("/api/auth/login", json={"username": "worker_w", "password": "worker-pw-123"})
    assert r.status_code == 200
    fresh = {"Authorization": f"Bearer {r.json()['token']}"}
    assert c.get("/api/work-orders", headers=fresh).status_code == 403
    # Definitely no write access (previously escalated to engineer perms).
    assert c.post("/api/work-orders", headers=fresh, json={"title": "X"}).status_code in (403, 422)


def test_planted_cross_org_location_ids_are_dropped_and_leak_nothing(db, org_a, org_b):
    # Org B's field + lot.
    farm_b = Farm(name="Secreto B", state="Jalisco", organization_id=org_b.org_id)
    db.add(farm_b)
    db.flush()
    lot_b = Lot(lot_code="LOT-B-SECRET", farm_id=farm_b.id,
                organization_id=org_b.org_id)
    db.add(lot_b)
    db.commit()

    # Org A admin creates a WO planting org B's ids: they must be dropped.
    wo = work_order_service.create_work_order(
        db,
        {"title": "Sneaky", "field_id": farm_b.id, "lot_id": lot_b.id},
        [],
        actor=org_a.username,
        organization_id=org_a.org_id,
    )
    db.commit()
    assert wo.field_id is None and wo.lot_id is None

    # And the same via update.
    wo2 = work_order_service.update_work_order(
        db, wo.id, {"lot_id": lot_b.id},
        organization_id=org_a.org_id,
    )
    db.commit()
    assert wo2.lot_id is None

    # Carbon by-lot / by-field for org A never mention org B labels.
    c = _client()
    for path in ("/api/carbon/by-lot", "/api/carbon/by-field"):
        body = c.get(path, headers=org_a.headers)
        assert body.status_code == 200
        assert "LOT-B-SECRET" not in body.text and "Secreto B" not in body.text
