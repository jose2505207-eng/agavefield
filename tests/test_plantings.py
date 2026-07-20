"""Plantings: creation for lots, cross-crop variety rejection, multiple
plantings per lot, and org/data-scope isolation."""
from __future__ import annotations

import pytest


def _crop(client, headers, code, name):
    return client.post("/api/crops", json={"code": code, "common_name": name},
                       headers=headers).json()


def _lot(db, org_id, code="LOT-1"):
    from app.models.database import Farm, Lot

    farm = Farm(name="Rancho", organization_id=org_id)
    db.add(farm)
    db.flush()
    lot = Lot(farm_id=farm.id, lot_code=code, crop_type="agave_azul", organization_id=org_id)
    db.add(lot)
    db.commit()
    return farm.id, lot.id


def test_create_agave_and_maize_plantings(client, db, org_a):
    farm_id, lot_id = _lot(db, org_a.org_id)
    agave = _crop(client, org_a.headers, "agave", "Agave")
    maize = _crop(client, org_a.headers, "maize", "Maize")

    r1 = client.post("/api/plantings",
                     json={"crop_id": agave["id"], "lot_id": lot_id, "farm_id": farm_id},
                     headers=org_a.headers)
    assert r1.status_code == 201, r1.text
    assert r1.json()["crop_code"] == "agave"
    assert r1.json()["planting_code"].startswith("PLT-")

    r2 = client.post("/api/plantings",
                     json={"crop_id": maize["id"], "lot_id": lot_id, "farm_id": farm_id},
                     headers=org_a.headers)
    assert r2.status_code == 201


def test_multiple_plantings_can_share_one_lot(client, db, org_a):
    """Rotation / intercropping: a lot may host several plantings."""
    farm_id, lot_id = _lot(db, org_a.org_id)
    agave = _crop(client, org_a.headers, "agave", "Agave")
    maize = _crop(client, org_a.headers, "maize", "Maize")
    client.post("/api/plantings", json={"crop_id": agave["id"], "lot_id": lot_id},
                headers=org_a.headers)
    client.post("/api/plantings", json={"crop_id": maize["id"], "lot_id": lot_id},
                headers=org_a.headers)
    rows = client.get(f"/api/plantings?lot_id={lot_id}", headers=org_a.headers).json()
    assert len(rows) == 2


def test_variety_must_belong_to_crop(client, db, org_a):
    farm_id, lot_id = _lot(db, org_a.org_id)
    agave = _crop(client, org_a.headers, "agave", "Agave")
    maize = _crop(client, org_a.headers, "maize", "Maize")
    # A variety under maize...
    maize_variety = client.post(f"/api/crops/{maize['id']}/varieties",
                                json={"code": "std", "name": "Std"},
                                headers=org_a.headers).json()
    # ...cannot be attached to an agave planting.
    r = client.post("/api/plantings",
                    json={"crop_id": agave["id"], "variety_id": maize_variety["id"],
                          "lot_id": lot_id},
                    headers=org_a.headers)
    assert r.status_code == 400
    assert "does not belong" in r.json()["detail"]


def test_planting_org_isolation(client, db, org_a, org_b):
    farm_a, lot_a = _lot(db, org_a.org_id, code="A1")
    agave = _crop(client, org_a.headers, "agave", "Agave")
    pid = client.post("/api/plantings", json={"crop_id": agave["id"], "lot_id": lot_a},
                      headers=org_a.headers).json()["id"]
    # Org B cannot see or fetch org A's planting.
    assert client.get(f"/api/plantings/{pid}", headers=org_b.headers).status_code == 404
    assert client.get("/api/plantings", headers=org_b.headers).json() == []


def test_cross_org_lot_dropped_not_linked(client, db, org_a, org_b):
    """A planted cross-org lot id behaves like a nonexistent one (dropped)."""
    farm_b, lot_b = _lot(db, org_b.org_id, code="B1")
    agave = _crop(client, org_a.headers, "agave", "Agave")
    r = client.post("/api/plantings",
                    json={"crop_id": agave["id"], "lot_id": lot_b},  # org B's lot
                    headers=org_a.headers)
    assert r.status_code == 201
    assert r.json()["lot_id"] is None  # silently dropped, not linked to org B


def test_close_planting_stamps_ended_at(client, db, org_a):
    farm_id, lot_id = _lot(db, org_a.org_id)
    agave = _crop(client, org_a.headers, "agave", "Agave")
    pid = client.post("/api/plantings", json={"crop_id": agave["id"], "lot_id": lot_id},
                      headers=org_a.headers).json()["id"]
    r = client.patch(f"/api/plantings/{pid}", json={"status": "closed"}, headers=org_a.headers)
    assert r.status_code == 200
    assert r.json()["status"] == "closed"
    assert r.json()["ended_at"] is not None
