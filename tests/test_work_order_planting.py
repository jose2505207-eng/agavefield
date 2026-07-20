"""Work orders with planting context: derivation, conflict rejection, legacy
compatibility, and duplication preserving planting_id."""
from __future__ import annotations


def _crop(client, headers, code="agave", name="Agave"):
    return client.post("/api/crops", json={"code": code, "common_name": name},
                       headers=headers).json()


def _farm_lot(db, org_id, code="LOT-1"):
    from app.models.database import Farm, Lot

    farm = Farm(name="Rancho", organization_id=org_id)
    db.add(farm)
    db.flush()
    lot = Lot(farm_id=farm.id, lot_code=code, crop_type="agave_azul", organization_id=org_id)
    db.add(lot)
    db.commit()
    return farm.id, lot.id


def _activity(db, org_id):
    from app.models.operations import Activity

    act = Activity(activity_name="Weeding", activity_category="maintenance",
                   organization_id=org_id, requires_photo_evidence=False,
                   default_required_photo_count=0)
    db.add(act)
    db.commit()
    return act.id


def _planting(client, headers, crop_id, lot_id=None, farm_id=None, season_id=None):
    body = {"crop_id": crop_id}
    if lot_id is not None:
        body["lot_id"] = lot_id
    if farm_id is not None:
        body["farm_id"] = farm_id
    if season_id is not None:
        body["season_id"] = season_id
    return client.post("/api/plantings", json=body, headers=headers).json()


def test_create_work_order_with_planting(client, db, org_a):
    farm_id, lot_id = _farm_lot(db, org_a.org_id)
    act = _activity(db, org_a.org_id)
    crop = _crop(client, org_a.headers)
    p = _planting(client, org_a.headers, crop["id"], lot_id=lot_id, farm_id=farm_id)

    r = client.post("/api/work-orders", json={
        "title": "Maize WO", "planting_id": p["id"],
        "items": [{"activity_id": act, "required_photo_count": 0}],
    }, headers=org_a.headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["planting_id"] == p["id"]
    # Location fields derived from the planting.
    assert body["lot_id"] == lot_id
    assert body["field_id"] == farm_id


def test_planting_conflict_rejected(client, db, org_a):
    farm_id, lot_id = _farm_lot(db, org_a.org_id, code="L1")
    _, other_lot = _farm_lot(db, org_a.org_id, code="L2")
    act = _activity(db, org_a.org_id)
    crop = _crop(client, org_a.headers)
    p = _planting(client, org_a.headers, crop["id"], lot_id=lot_id, farm_id=farm_id)

    r = client.post("/api/work-orders", json={
        "title": "Conflict WO", "planting_id": p["id"], "lot_id": other_lot,
        "items": [{"activity_id": act, "required_photo_count": 0}],
    }, headers=org_a.headers)
    assert r.status_code == 400
    assert "conflicts with the selected planting" in r.json()["detail"]


def test_matching_location_is_accepted(client, db, org_a):
    farm_id, lot_id = _farm_lot(db, org_a.org_id)
    act = _activity(db, org_a.org_id)
    crop = _crop(client, org_a.headers)
    p = _planting(client, org_a.headers, crop["id"], lot_id=lot_id, farm_id=farm_id)
    # Supplying the SAME lot as the planting is fine.
    r = client.post("/api/work-orders", json={
        "title": "OK WO", "planting_id": p["id"], "lot_id": lot_id,
        "items": [{"activity_id": act, "required_photo_count": 0}],
    }, headers=org_a.headers)
    assert r.status_code == 201


def test_legacy_work_order_without_planting_still_works(client, db, org_a):
    _, lot_id = _farm_lot(db, org_a.org_id)
    act = _activity(db, org_a.org_id)
    r = client.post("/api/work-orders", json={
        "title": "Legacy WO", "lot_id": lot_id,
        "items": [{"activity_id": act, "required_photo_count": 0}],
    }, headers=org_a.headers)
    assert r.status_code == 201
    assert r.json()["planting_id"] is None
    assert r.json()["lot_id"] == lot_id


def test_closed_planting_rejected_for_new_work_order(client, db, org_a):
    farm_id, lot_id = _farm_lot(db, org_a.org_id)
    act = _activity(db, org_a.org_id)
    crop = _crop(client, org_a.headers)
    p = _planting(client, org_a.headers, crop["id"], lot_id=lot_id)
    client.patch(f"/api/plantings/{p['id']}", json={"status": "closed"}, headers=org_a.headers)
    r = client.post("/api/work-orders", json={
        "title": "WO on closed planting", "planting_id": p["id"],
        "items": [{"activity_id": act, "required_photo_count": 0}],
    }, headers=org_a.headers)
    assert r.status_code == 400
    assert "planned/active" in r.json()["detail"]


def test_duplicate_preserves_planting_id(client, db, org_a):
    farm_id, lot_id = _farm_lot(db, org_a.org_id)
    act = _activity(db, org_a.org_id)
    crop = _crop(client, org_a.headers)
    p = _planting(client, org_a.headers, crop["id"], lot_id=lot_id, farm_id=farm_id)
    wo_id = client.post("/api/work-orders", json={
        "title": "Original", "planting_id": p["id"],
        "items": [{"activity_id": act, "required_photo_count": 0}],
    }, headers=org_a.headers).json()["id"]

    dup = client.post(f"/api/work-orders/{wo_id}/duplicate", headers=org_a.headers)
    assert dup.status_code in (200, 201), dup.text
    assert dup.json()["planting_id"] == p["id"]


def test_duplicate_works_even_after_planting_closed(client, db, org_a):
    farm_id, lot_id = _farm_lot(db, org_a.org_id)
    act = _activity(db, org_a.org_id)
    crop = _crop(client, org_a.headers)
    p = _planting(client, org_a.headers, crop["id"], lot_id=lot_id, farm_id=farm_id)
    wo_id = client.post("/api/work-orders", json={
        "title": "Original", "planting_id": p["id"],
        "items": [{"activity_id": act, "required_photo_count": 0}],
    }, headers=org_a.headers).json()["id"]
    # Planting closes after the source WO exists.
    client.patch(f"/api/plantings/{p['id']}", json={"status": "closed"}, headers=org_a.headers)
    dup = client.post(f"/api/work-orders/{wo_id}/duplicate", headers=org_a.headers)
    assert dup.status_code in (200, 201), dup.text
    assert dup.json()["planting_id"] == p["id"]
