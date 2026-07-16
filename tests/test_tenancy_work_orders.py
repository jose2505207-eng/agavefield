"""Tenant isolation for the work-order lifecycle (create/send/complete/photos).

Exercises org_a vs org_b through the HTTP API:
- list endpoints only return the caller's org rows,
- cross-org detail-by-id looks nonexistent (404, never 403),
- cross-org mutations (patch/cancel/send/link/duplicate) look nonexistent (404),
- creations land in the caller's org (organization_id set on the row),
- the token-authorized worker flow (photo upload + submission) inherits the
  parent work order's organization_id on every row it creates.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import tiny_jpeg_bytes as _img

from app.models.operations import (
    ExecutionRecord,
    PhotoEvidence,
    TimelineEvent,
    WorkOrder,
    WorkOrderItem,
)
from app.services import image_service, weather_service


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    # Stub storage (no real S3) and weather (no real HTTP) for offline tests.
    monkeypatch.setattr(
        image_service, "store_image_bytes",
        lambda data, ext="jpg": image_service.StoredImage(
            image_url="http://stub/p.jpg", thumbnail_url="http://stub/t.jpg"),
    )
    monkeypatch.setattr(
        weather_service, "get_current_weather",
        lambda lat, lon: {"temperature_c": 30.0, "humidity_percent": 40.0,
                          "precipitation_mm": 0.0, "wind_speed_kmh": 10.0,
                          "recent_rain_mm": 2.0, "source": "test"},
    )
    monkeypatch.setattr(
        weather_service, "get_forecast",
        lambda lat, lon, days=1: [{"date": "2026-07-16", "temp_max_c": 33.0,
                                   "temp_min_c": 18.0, "precip_prob": 20, "precip_mm": 1.0}],
    )


def _client():
    from app.main import app
    return TestClient(app)


def _make_activity(c: TestClient, headers, name="Fertilization"):
    r = c.post("/api/activities", json={"activity_name": name,
               "carbon_factor_value": 100.0, "carbon_factor_unit": "kgCO2e_per_ha"},
               headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _make_lot(db, org_id, lot_code="LOT-A1"):
    """A real lot owned by ``org_id`` — work-order location FKs are validated
    against the caller's org, so a planted/nonexistent lot_id is now dropped."""
    from app.models.database import Farm, Lot

    farm = Farm(name="Rancho A", state="Jalisco", organization_id=org_id)
    db.add(farm)
    db.flush()
    lot = Lot(lot_code=lot_code, farm_id=farm.id, organization_id=org_id)
    db.add(lot)
    db.commit()
    return lot.id


def _make_work_order(c: TestClient, headers, title="Fertilize lot", lot_id=None, **extra):
    a = _make_activity(c, headers)
    r = c.post("/api/work-orders", json={
        "title": title, "lot_id": lot_id, "assigned_to_email": "w@x.com",
        "items": [{"activity_id": a["id"], "planned_surface_area_value": 2.0,
                   "planned_surface_area_unit": "ha", "required_photo_count": 1}],
        **extra,
    }, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_creation_lands_in_callers_org(db, org_a):
    c = _client()
    lot_id = _make_lot(db, org_a.org_id)
    wo = _make_work_order(c, org_a.headers, lot_id=lot_id)
    row = db.get(WorkOrder, wo["id"])
    assert row is not None
    assert row.organization_id == org_a.org_id
    # Checklist items and timeline events inherit the same tenant.
    items = db.query(WorkOrderItem).filter_by(work_order_id=row.id).all()
    assert items and all(i.organization_id == org_a.org_id for i in items)
    events = db.query(TimelineEvent).filter_by(related_work_order_id=row.id).all()
    assert events and all(e.organization_id == org_a.org_id for e in events)


def test_list_isolation(org_a, org_b):
    c = _client()
    _make_work_order(c, org_a.headers, title="Alpha job")
    _make_work_order(c, org_b.headers, title="Beta job")

    titles_a = {w["title"] for w in c.get("/api/work-orders", headers=org_a.headers).json()}
    titles_b = {w["title"] for w in c.get("/api/work-orders", headers=org_b.headers).json()}
    assert titles_a == {"Alpha job"}
    assert titles_b == {"Beta job"}


def test_cross_org_detail_is_404_not_403(org_a, org_b):
    c = _client()
    wo = _make_work_order(c, org_a.headers)
    # Cross-org detail must look nonexistent, never forbidden.
    r = c.get(f"/api/work-orders/{wo['id']}", headers=org_b.headers)
    assert r.status_code == 404, r.text
    # The owner still sees it.
    assert c.get(f"/api/work-orders/{wo['id']}", headers=org_a.headers).status_code == 200


def test_cross_org_mutations_are_404(db, org_a, org_b):
    c = _client()
    wo = _make_work_order(c, org_a.headers)
    wid = wo["id"]

    assert c.patch(f"/api/work-orders/{wid}", json={"title": "hijacked"},
                   headers=org_b.headers).status_code == 404
    assert c.post(f"/api/work-orders/{wid}/cancel", headers=org_b.headers).status_code == 404
    assert c.post(f"/api/work-orders/{wid}/send", headers=org_b.headers).status_code == 404
    assert c.post(f"/api/work-orders/{wid}/link", headers=org_b.headers).status_code == 404
    assert c.post(f"/api/work-orders/{wid}/duplicate", headers=org_b.headers).status_code == 404

    # The row is untouched and still owned by org_a.
    row = db.get(WorkOrder, wid)
    assert row.title == wo["title"] and row.status == "draft"
    assert row.organization_id == org_a.org_id

    # Sanity: the owner can still mutate it.
    assert c.patch(f"/api/work-orders/{wid}", json={"title": "renamed by owner"},
                   headers=org_a.headers).status_code == 200


def test_cross_org_catalog_ids_do_not_leak_factors(db, org_a, org_b):
    """A work order referencing another org's activity id must not snapshot that
    org's carbon factors — the foreign catalog row is treated as absent."""
    c = _client()
    foreign_activity = _make_activity(c, org_b.headers, name="Foreign spray")
    r = c.post("/api/work-orders", json={
        "title": "Sneaky", "items": [{"activity_id": foreign_activity["id"],
                                      "planned_surface_area_value": 2.0,
                                      "planned_surface_area_unit": "ha"}],
    }, headers=org_a.headers)
    assert r.status_code == 201, r.text
    item = db.query(WorkOrderItem).filter_by(work_order_id=r.json()["id"]).one()
    assert item.planned_carbon_kgco2e is None
    assert item.planned_carbon_factor_value is None


def test_token_worker_flow_inherits_parent_org(db, org_a, org_b):
    """Photo upload + submission are token-authorized (no session) and every row
    they create carries the parent work order's organization_id."""
    c = _client()
    lot_id = _make_lot(db, org_a.org_id)
    wo = _make_work_order(c, org_a.headers, lot_id=lot_id)
    item_id = wo["items"][0]["id"]
    send = c.post(f"/api/work-orders/{wo['id']}/send", headers=org_a.headers).json()
    token = send["dev_link"].rsplit("/", 1)[-1]

    # Token routes work with NO auth headers at all.
    assert c.get(f"/api/work-orders/complete/{token}/data").status_code == 200

    up = c.post("/api/photos/upload",
                data={"token": token, "work_order_item_id": str(item_id),
                      "gps_latitude": "20.88", "gps_longitude": "-103.83"},
                files={"file": ("p.jpg", _img(), "image/jpeg")})
    assert up.status_code == 201, up.text
    photo_id = up.json()["id"]

    res = c.post(f"/api/work-orders/complete/{token}/submit", json={
        "submitted_by_name": "Juan", "gps_latitude": 20.88, "gps_longitude": -103.83,
        "items": [{"work_order_item_id": item_id, "actual_surface_area_value": 3.0,
                   "actual_surface_area_unit": "ha", "manual_note": "Done",
                   "evidence_photo_ids": [photo_id]}],
    })
    assert res.status_code == 200, res.text
    er_id = res.json()["executions"][0]["execution_record_id"]

    photo = db.get(PhotoEvidence, photo_id)
    er = db.get(ExecutionRecord, er_id)
    assert photo.organization_id == org_a.org_id
    assert er.organization_id == org_a.org_id
    if er.weather_snapshot_id:
        from app.models.operations import OpsWeatherSnapshot
        snap = db.get(OpsWeatherSnapshot, er.weather_snapshot_id)
        assert snap.organization_id == org_a.org_id
    events = db.query(TimelineEvent).filter_by(related_execution_record_id=er_id).all()
    assert events and all(e.organization_id == org_a.org_id for e in events)

    # The submission is invisible to the other tenant via the staff photo list.
    ids_b = {p["id"] for p in c.get("/api/photos", headers=org_b.headers).json()}
    assert photo_id not in ids_b
    ids_a = {p["id"] for p in c.get("/api/photos", headers=org_a.headers).json()}
    assert photo_id in ids_a


def test_unauthenticated_work_order_access_is_rejected():
    c = _client()
    assert c.get("/api/work-orders").status_code == 401
    assert c.post("/api/work-orders", json={"title": "nope", "items": []}).status_code == 401
