"""Phase 1 tenancy: agronomy read surfaces are hard-isolated per organization.

Lots, passports, dashboard aggregates, map zones, and weekly reports must show
ONLY the caller's organization: cross-org ids look nonexistent (404, never 403)
and org B's volume never moves org A's numbers.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from app.models.database import AgavePassport, FieldObservation, Lot

_SEQ = iter(range(1, 100_000))


def _lot(db, org_id, code=None):
    lot = Lot(lot_code=code or f"L-{next(_SEQ)}", organization_id=org_id)
    db.add(lot)
    db.commit()
    return lot


def _passport(db, org_id, **fields):
    p = AgavePassport(
        passport_code=f"AGV-T-{next(_SEQ)}", organization_id=org_id, **fields
    )
    db.add(p)
    db.commit()
    return p


def _obs(db, org_id, **fields):
    fields.setdefault("observed_at", datetime.utcnow())
    o = FieldObservation(organization_id=org_id, **fields)
    db.add(o)
    db.commit()
    return o


# --------------------------------------------------------------------------- #
# (a) list isolation
# --------------------------------------------------------------------------- #
def test_lot_list_is_org_isolated(db, client, org_a, org_b):
    _lot(db, org_a.org_id, code="A-LOT")
    _lot(db, org_b.org_id, code="B-LOT")

    codes_a = {r["lot_code"] for r in client.get("/lots", headers=org_a.headers).json()}
    codes_b = {r["lot_code"] for r in client.get("/lots", headers=org_b.headers).json()}
    assert codes_a == {"A-LOT"}
    assert codes_b == {"B-LOT"}


def test_passport_list_is_org_isolated(db, client, org_a, org_b):
    pa = _passport(db, org_a.org_id, label="A plant")
    pb = _passport(db, org_b.org_id, label="B plant")

    ids_a = {r["id"] for r in client.get("/api/passports", headers=org_a.headers).json()}
    assert pa.id in ids_a and pb.id not in ids_a


def test_map_zones_are_org_isolated(db, client, org_a, org_b):
    _passport(db, org_a.org_id, latitude=20.1, longitude=-103.1, zone_name="A-zone")
    _passport(db, org_b.org_id, latitude=20.2, longitude=-103.2, zone_name="B-zone")

    zones = {z["zone_name"] for z in client.get("/api/map/zones", headers=org_a.headers).json()}
    assert zones == {"A-zone"}


# --------------------------------------------------------------------------- #
# (b) cross-org detail-by-id -> 404 (never 403)
# --------------------------------------------------------------------------- #
def test_cross_org_lot_detail_is_404(db, client, org_a, org_b):
    lot_b = _lot(db, org_b.org_id)
    assert client.get(f"/lots/{lot_b.id}", headers=org_a.headers).status_code == 404
    assert client.get(f"/lots/{lot_b.id}/observations", headers=org_a.headers).status_code == 404
    # Same id resolves fine for its owner.
    assert client.get(f"/lots/{lot_b.id}", headers=org_b.headers).status_code == 200


def test_cross_org_passport_detail_is_404(db, client, org_a, org_b):
    p_b = _passport(db, org_b.org_id)
    for path in (
        f"/api/passports/{p_b.id}",
        f"/api/passports/{p_b.id}/photos/compare",
        f"/api/passports/{p_b.id}/timeline",
    ):
        assert client.get(path, headers=org_a.headers).status_code == 404, path
    assert client.get(f"/api/passports/{p_b.id}", headers=org_b.headers).status_code == 200


# --------------------------------------------------------------------------- #
# (c) cross-org mutation -> 404
# --------------------------------------------------------------------------- #
def test_cross_org_passport_update_is_404(db, client, org_a, org_b):
    p_b = _passport(db, org_b.org_id, label="original")
    r = client.patch(
        f"/api/passports/{p_b.id}", json={"label": "hijacked"}, headers=org_a.headers
    )
    assert r.status_code == 404
    db.refresh(p_b)
    assert p_b.label == "original"


# --------------------------------------------------------------------------- #
# (d) creations land in the caller's org
# --------------------------------------------------------------------------- #
def test_lot_create_lands_in_caller_org(db, client, org_a, org_b):
    r = client.post("/lots", json={"lot_code": "NEW-A"}, headers=org_a.headers)
    assert r.status_code == 201
    row = db.get(Lot, r.json()["id"])
    assert row.organization_id == org_a.org_id
    # Invisible to org B.
    assert client.get(f"/lots/{row.id}", headers=org_b.headers).status_code == 404


def test_passport_create_lands_in_caller_org(db, client, org_a, org_b):
    r = client.post("/api/passports", json={"label": "mine"}, headers=org_b.headers)
    assert r.status_code == 201
    row = db.get(AgavePassport, r.json()["id"])
    assert row.organization_id == org_b.org_id
    assert client.get(f"/api/passports/{row.id}", headers=org_a.headers).status_code == 404


def test_report_generate_persists_in_caller_org(db, client, org_a):
    from app.models.database import WeeklyReport

    r = client.post("/api/reports/weekly/generate", headers=org_a.headers)
    assert r.status_code == 200
    report_id = r.json()["report_id"]
    assert db.get(WeeklyReport, report_id).organization_id == org_a.org_id


# --------------------------------------------------------------------------- #
# aggregates: org B data does not change org A numbers
# --------------------------------------------------------------------------- #
def test_dashboard_summary_unmoved_by_other_org_volume(db, client, org_a, org_b):
    _obs(db, org_a.org_id, severity="high", image_url="http://x/a.jpg")

    before = client.get("/dashboard/summary", headers=org_a.headers).json()
    assert before["total_observations"] == 1
    assert before["photo_count"] == 1

    for _ in range(20):
        _obs(db, org_b.org_id, severity="critical", image_url="http://x/b.jpg",
             needs_human_review=True, follow_up_needed=True)

    after = client.get("/dashboard/summary", headers=org_a.headers).json()
    assert after == before

    b = client.get("/dashboard/summary", headers=org_b.headers).json()
    assert b["total_observations"] == 20


def test_dashboard_lists_and_ranking_are_org_isolated(db, client, org_a, org_b):
    lot_a = _lot(db, org_a.org_id)
    lot_b = _lot(db, org_b.org_id)
    oa = _obs(db, org_a.org_id, lot_id=lot_a.id, severity="high",
              thumbnail_url="http://x/ta.jpg", latitude=20.1, longitude=-103.1)
    ob = _obs(db, org_b.org_id, lot_id=lot_b.id, severity="critical",
              thumbnail_url="http://x/tb.jpg", latitude=20.2, longitude=-103.2)

    recent = client.get("/dashboard/recent-observations", headers=org_a.headers).json()
    assert {r["id"] for r in recent} == {oa.id}

    gallery = client.get("/dashboard/gallery", headers=org_a.headers).json()
    assert {r["id"] for r in gallery} == {oa.id}

    ranking = client.get("/dashboard/lot-risk-ranking", headers=org_a.headers).json()
    assert {r["lot_id"] for r in ranking} == {lot_a.id}

    points = client.get("/dashboard/map-points", headers=org_a.headers).json()
    assert {p["observation_id"] for p in points} == {oa.id}
    assert all(p["observation_id"] != ob.id for p in points)


def test_weekly_report_numbers_are_org_isolated(db, client, org_a, org_b):
    _obs(db, org_a.org_id, image_url="http://x/a.jpg", diagnosis="a-issue")
    _passport(db, org_a.org_id, risk_level="high", lot_name="A-risky")
    # Org B noise: observations, high-risk passports.
    for _ in range(5):
        _obs(db, org_b.org_id, image_url="http://x/b.jpg", diagnosis="b-issue")
    _passport(db, org_b.org_id, risk_level="critical", lot_name="B-risky")

    rep = client.get("/api/reports/weekly?regenerate=true", headers=org_a.headers).json()
    assert rep["observation_count"] == 1
    assert rep["photo_count"] == 1
    assert [i["issue"] for i in rep["top_issues"]] == ["a-issue"]
    assert {z["lot_name"] for z in rep["high_risk_zones"]} == {"A-risky"}


def test_stored_weekly_report_not_served_cross_org(db, client, org_a, org_b):
    # Org A persists a report; org B asking for the latest must not get it.
    gen = client.post("/api/reports/weekly/generate", headers=org_a.headers)
    assert gen.status_code == 200

    rep_b = client.get("/api/reports/weekly", headers=org_b.headers).json()
    assert "report_id" not in rep_b  # generated fresh for B, not A's stored payload
    assert rep_b["observation_count"] == 0


# --------------------------------------------------------------------------- #
# auth is mandatory (no open mode)
# --------------------------------------------------------------------------- #
def test_agronomy_routes_require_auth(client):
    for path in ("/lots", "/api/passports", "/dashboard/summary",
                 "/api/map/zones", "/api/reports/weekly"):
        assert client.get(path).status_code == 401, path
