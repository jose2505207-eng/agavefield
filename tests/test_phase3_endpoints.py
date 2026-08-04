"""Phase 3 backend support: executions list + JSON completion-by-token.

Phase 1 tenancy: admin requests carry the org A session; the worker
completion page stays token-authorized (public).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.services import weather_service


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setattr(weather_service, "get_current_weather",
                        lambda lat, lon: {"temperature_c": 28.0, "source": "test"})
    monkeypatch.setattr(weather_service, "get_forecast", lambda lat, lon, days=1: [])


def _client():
    from app.main import app
    return TestClient(app)


def _submit(c, headers):
    a = c.post("/api/activities", json={"activity_name": "Fertilization",
               "carbon_factor_value": 100.0, "carbon_factor_unit": "kgCO2e_per_ha"},
               headers=headers).json()
    wo = c.post("/api/work-orders", json={"title": "WO", "lot_id": 1, "assigned_to_email": "w@x.com",
                "items": [{"activity_id": a["id"], "required_photo_count": 0}]},
                headers=headers).json()
    token = c.post(f"/api/work-orders/{wo['id']}/send", headers=headers).json()["dev_link"].rsplit("/", 1)[-1]
    # Worker submission is token-authorized: no session headers on purpose.
    er = c.post(f"/api/work-orders/complete/{token}/submit", json={
        "gps_latitude": 20.88, "gps_longitude": -103.83,
        "items": [{"work_order_item_id": wo["items"][0]["id"], "manual_note": "done",
                   "actual_surface_area_value": 2.0, "actual_surface_area_unit": "ha"}]}).json()
    return wo, token, er["executions"][0]["execution_record_id"]


def test_list_executions(db, auth_headers):
    c = _client()
    wo, token, er_id = _submit(c, auth_headers)
    rows = c.get("/api/executions", headers=auth_headers).json()
    assert any(r["id"] == er_id for r in rows)
    # filter by work order
    filtered = c.get(f"/api/executions?work_order_id={wo['id']}", headers=auth_headers).json()
    assert filtered and all(r["work_order_id"] == wo["id"] for r in filtered)


def test_execution_reads_carry_the_work_order_code(db, auth_headers):
    """The execution board must show "WO-2026-0001", not a raw pk.

    ``work_order_code`` is decorated onto the ORM rows rather than stored, so
    every read path has to opt in — the list, the single read, and the review
    queue all go through execution_service.attach_work_order_codes.
    """
    c = _client()
    wo, _token, er_id = _submit(c, auth_headers)
    code = wo["work_order_code"]

    rows = c.get("/api/executions", headers=auth_headers).json()
    assert [r["work_order_code"] for r in rows if r["id"] == er_id] == [code]

    one = c.get(f"/api/executions/{er_id}", headers=auth_headers).json()
    assert one["work_order_code"] == code

    queue = c.get("/api/review-queue", headers=auth_headers).json()
    assert [r["work_order_code"] for r in queue if r["id"] == er_id] == [code]


def test_completion_data_by_token(db, auth_headers):
    c = _client()
    wo, token, _ = _submit(c, auth_headers)
    data = c.get(f"/api/work-orders/complete/{token}/data").json()
    assert data["work_order"]["code"] == wo["work_order_code"]
    assert len(data["items"]) == 1 and "activity_name" in data["items"][0]
    # bad token → 404
    assert c.get("/api/work-orders/complete/bad/data").status_code == 404
