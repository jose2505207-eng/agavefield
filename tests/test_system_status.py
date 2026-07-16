"""Increment ⑦: system readiness/status endpoint (org-scoped since Phase 1)."""
from __future__ import annotations

from app.models.operations import Activity, Product


def test_status_reports_readiness(db, client, org_a):
    s = client.get("/api/system/status", headers=org_a.headers).json()
    assert s["database"]["connected"] is True
    assert s["rbac_enforced"] is True            # Phase 1: sessions are mandatory
    assert s["ai_image_analysis_enabled"] is False
    assert "products" in s["counts"] and "pending_review" in s["counts"]
    # Empty catalogs → not go-live ready
    assert s["go_live_ready"] is False


def test_status_go_live_ready_after_catalogs(db, client, org_a):
    db.add_all([
        Product(product_name="Compost", organization_id=org_a.org_id),
        Activity(activity_name="Compost application", organization_id=org_a.org_id),
    ])
    db.commit()
    s = client.get("/api/system/status", headers=org_a.headers).json()
    assert s["counts"]["products"] >= 1 and s["counts"]["activities"] >= 1
    # local storage + console email are "configured" in dev → ready once catalogs exist
    assert s["go_live_ready"] is True


def test_status_requires_auth(db, client):
    assert client.get("/api/system/status").status_code == 401
